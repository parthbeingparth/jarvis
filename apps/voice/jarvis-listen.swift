// jarvis-listen — resident on-device speech recognition service.
//
// Runs as a long-lived background process and serves newline-delimited JSON over
// a Unix socket. Staying resident is the point: launching a fresh recognizer per
// utterance cost roughly a second of LaunchServices, TCC and audio-engine setup,
// during which the user was already talking, so the opening words were lost and
// the transcript came back wrong.
//
// Recognition uses SpeechAnalyzer/SpeechTranscriber (macOS 26), the same
// on-device engine behind system dictation. It is substantially more accurate
// than SFSpeechRecognizer's on-device path, streams volatile results as the user
// speaks, and keeps audio on the machine.
//
// Protocol — one JSON object per line, in both directions:
//   → {"command":"ping"}
//   ← {"type":"pong","ready":true,"locale":"en-GB"}
//   → {"command":"listen","timeout":12,"locale":"en-GB"}
//   ← {"type":"partial","transcript":"what is the"}      (repeatedly)
//   ← {"type":"final","transcript":"what is the weather"}
//   → {"command":"stop"}     finalize whatever has been heard so far
//   ← {"type":"error","reason":"…"}
//
// Usage: jarvis-listen --socket /path/to/stt.sock [--locale en-GB]

import AVFoundation
import AppKit
import ApplicationServices
import CoreGraphics
import Darwin
import Foundation
import Speech

// MARK: - Wire format

struct Command: Decodable {
    var command: String
    var timeout: Double?
    var locale: String?
    /// "wake" keeps the analyzer up through ambient silence so the phrase is
    /// not lost while the engine is torn down between short windows.
    var mode: String?
}

func encodeLine(_ fields: [String: Any]) -> Data {
    let object = try? JSONSerialization.data(withJSONObject: fields, options: [])
    var line = object ?? Data("{\"type\":\"error\",\"reason\":\"encoding failed\"}".utf8)
    line.append(0x0A)
    return line
}

func log(_ message: String) {
    FileHandle.standardError.write(Data("[jarvis-listen] \(message)\n".utf8))
}

// MARK: - Audio

/// Converts microphone buffers and feeds them to the analyzer, and measures
/// speech activity along the way.
///
/// This deliberately runs synchronously on the audio thread. Handing each buffer
/// to the actor through an unstructured `Task` reordered them — tasks carry no
/// ordering guarantee — and the recognizer received scrambled audio, producing
/// transcripts that were recognisably related to the words but mangled.
final class AudioPump: @unchecked Sendable {
    private let lock = NSLock()
    private let analyzerFormat: AVAudioFormat
    private let continuation: AsyncStream<AnalyzerInput>.Continuation
    private var converter: AVAudioConverter?

    private var noiseFloor: Float = 0
    private var calibrationFrames = 0
    private var voiced = 0.0
    private var lastVoice = Date()
    private var speaking = false
    /// Short ring buffer so the recognizer still hears the start of the first word
    private var preroboll: [AVAudioPCMBuffer] = []

    /// Frames of ambience used to establish the room's noise floor. Rooms differ
    /// far too much for a fixed threshold to be reliable.
    private static let calibrationTarget = 8
    /// Quiet speech can sit near 0.003 RMS; keep this low enough to catch it,
    /// but not so low that room noise keeps resetting the silence clock.
    private static let minimumThreshold: Float = 0.003
    /// Dynamic gate above the calibrated noise floor.
    private static let noiseMultiplier: Float = 1.4
    /// Minimum voiced audio before accepting a turn (seconds).
    static let minVoicedSeconds = 0.22
    /// Trailing pause after speech before the turn ends (seconds).
    /// Short enough to feel responsive; hangover stays longer so ASR still
    /// receives the tail while we decide.
    static let silenceLimit = 0.7
    /// How long to wait for the user to begin speaking (non-wake modes).
    static let leadIn = 8.0
    /// How much pre-speech audio to keep so the opening consonant isn't clipped
    private static let prerollFrames = 12
    /// Once speech has begun, keep feeding through gaps this long. Conversational
    /// speech dips below any threshold between words and on unvoiced consonants,
    /// so gating those out mid-sentence is what forced slow, loud dictation.
    /// Must exceed the end-of-turn silence limit, or the turn ends before the
    /// audio does.
    private static let hangover = 0.95
    /// After the transcript stops changing, wait this long before hanging up
    /// (ASR often revises the last word for a beat).
    static let transcriptSettle = 0.22
    /// If the transcript already looks finished, end a bit sooner.
    static let silenceLimitComplete = 0.5

    init(analyzerFormat: AVAudioFormat, continuation: AsyncStream<AnalyzerInput>.Continuation) {
        self.analyzerFormat = analyzerFormat
        self.continuation = continuation
    }

    var voicedSeconds: Double {
        lock.lock(); defer { lock.unlock() }
        return voiced
    }

    var lastVoiceAt: Date {
        lock.lock(); defer { lock.unlock() }
        return lastVoice
    }

    var isSpeaking: Bool {
        lock.lock(); defer { lock.unlock() }
        return speaking
    }

    func prepare(inputFormat: AVAudioFormat) {
        lock.lock(); defer { lock.unlock() }
        converter = AVAudioConverter(from: inputFormat, to: analyzerFormat)
        noiseFloor = 0
        calibrationFrames = 0
        voiced = 0
        speaking = false
        preroboll.removeAll(keepingCapacity: true)
        lastVoice = Date()
    }

    func handle(buffer: AVAudioPCMBuffer) {
        lock.lock(); defer { lock.unlock() }

        let level = Self.level(of: buffer)
        let seconds = Double(buffer.frameLength) / buffer.format.sampleRate

        if calibrationFrames < Self.calibrationTarget {
            calibrationFrames += 1
            noiseFloor = max(noiseFloor, level)
            // Still buffered: someone who clicks and speaks immediately would
            // otherwise lose the first quarter second to calibration.
            hold(buffer)
            return
        }

        let threshold = max(noiseFloor * Self.noiseMultiplier, Self.minimumThreshold)
        let isVoice = level > threshold

        if isVoice {
            voiced += seconds
            lastVoice = Date()
            if !speaking {
                speaking = true
                // Flush the brief pre-roll so the first phoneme isn't lost
                for held in preroboll { yield(held) }
                preroboll.removeAll(keepingCapacity: true)
            }
            yield(buffer)
            return
        }

        if speaking {
            // Mid-sentence quiet is part of the sentence. Feed it, so the
            // recognizer receives one continuous stretch of audio and can use
            // the pauses as word boundaries rather than being handed a splice
            // of two unrelated moments.
            //
            // Do NOT refresh lastVoice here. Quiet hangover buffers must not
            // reset the silence clock — that stuck wake turns for tens of
            // seconds until the listen timeout. Real energy above threshold
            // updates lastVoice; silenceLimit ends the turn while hangover
            // (which is longer) is still feeding audio to the recognizer.
            if Date().timeIntervalSince(lastVoice) <= Self.hangover {
                yield(buffer)
            }
            // Past the hangover the turn is over. Feeding the tail from here on
            // only invites the model to invent a trailing clause from silence.
            return
        }

        // Quiet lead-in: hold a short ring buffer, but do not send silence to the
        // recognizer. Neural ASR invents words from ambient quiet, which is why
        // earlier transcripts opened with nonsense before the real sentence.
        hold(buffer)
    }

    /// Buffers from the tap are reused by the engine, so they must be copied
    /// before being parked in the pre-roll.
    private func hold(_ buffer: AVAudioPCMBuffer) {
        guard let copy = Self.copy(buffer) else { return }
        preroboll.append(copy)
        if preroboll.count > Self.prerollFrames {
            preroboll.removeFirst(preroboll.count - Self.prerollFrames)
        }
    }

    private static func copy(_ buffer: AVAudioPCMBuffer) -> AVAudioPCMBuffer? {
        guard let clone = AVAudioPCMBuffer(pcmFormat: buffer.format, frameCapacity: buffer.frameLength) else {
            return nil
        }
        clone.frameLength = buffer.frameLength
        let bytes = Int(buffer.frameLength) * Int(buffer.format.streamDescription.pointee.mBytesPerFrame)
        guard bytes > 0 else { return clone }
        if let src = buffer.audioBufferList.pointee.mBuffers.mData,
           let dst = clone.audioBufferList.pointee.mBuffers.mData {
            memcpy(dst, src, bytes)
        }
        return clone
    }

    private func yield(_ buffer: AVAudioPCMBuffer) {
        guard let converter else { return }
        let ratio = analyzerFormat.sampleRate / buffer.format.sampleRate
        let capacity = AVAudioFrameCount(Double(buffer.frameLength) * ratio) + 1024
        guard let converted = AVAudioPCMBuffer(pcmFormat: analyzerFormat, frameCapacity: capacity) else {
            return
        }

        var consumed = false
        var error: NSError?
        converter.convert(to: converted, error: &error) { _, status in
            if consumed {
                status.pointee = .noDataNow
                return nil
            }
            consumed = true
            status.pointee = .haveData
            return buffer
        }

        if error != nil || converted.frameLength == 0 { return }
        continuation.yield(AnalyzerInput(buffer: converted))
    }

    private static func level(of buffer: AVAudioPCMBuffer) -> Float {
        guard let channel = buffer.floatChannelData?[0] else { return 0 }
        let count = Int(buffer.frameLength)
        guard count > 0 else { return 0 }
        var sum: Float = 0
        for index in 0..<count {
            let sample = channel[index]
            sum += sample * sample
        }
        return (sum / Float(count)).squareRoot()
    }
}

// MARK: - Recognition

/// Owns the microphone and the transcriber. One instance for the process
/// lifetime, so per-utterance cost is just starting the audio engine.
actor Recognizer {
    private let engine = AVAudioEngine()
    private var defaultLocale: Locale
    private var prepared = false
    private var listening = false

    private var analyzer: SpeechAnalyzer?
    private var transcriber: SpeechTranscriber?
    private var analyzerFormat: AVAudioFormat?
    private var pump: AudioPump?

    init(locale: Locale) {
        defaultLocale = locale
    }

    var localeIdentifier: String { defaultLocale.identifier(.bcp47) }
    var isPrepared: Bool { prepared }
    var isListening: Bool { listening }

    /// Requests permission and installs the locale's model. Called once at
    /// startup so the first utterance doesn't pay for it.
    func prepare() async throws {
        if prepared { return }

        guard await requestMicrophoneAccess() else {
            throw Failure("microphone access denied")
        }

        let resolved = await SpeechTranscriber.supportedLocale(equivalentTo: defaultLocale)
        guard let resolved else {
            throw Failure("locale \(defaultLocale.identifier) is not supported for transcription")
        }
        defaultLocale = resolved

        let probe = SpeechTranscriber(locale: resolved, preset: .progressiveTranscription)
        if let request = try await AssetInventory.assetInstallationRequest(supporting: [probe]) {
            log("downloading speech model for \(resolved.identifier(.bcp47))…")
            try await request.downloadAndInstall()
        }
        _ = try? await AssetInventory.reserve(locale: resolved)

        analyzerFormat = await SpeechAnalyzer.bestAvailableAudioFormat(compatibleWith: [probe])
        prepared = true
        log("ready — locale \(resolved.identifier(.bcp47))")
    }

    private func requestMicrophoneAccess() async -> Bool {
        if AVCaptureDevice.authorizationStatus(for: .audio) == .authorized { return true }
        return await AVCaptureDevice.requestAccess(for: .audio)
    }

    /// Captures one utterance, invoking `onPartial` as the text firms up.
    /// Returns the final transcript, or nil if nothing was said.
    func listen(
        timeout: Double,
        locale: String?,
        mode: String?,
        onPartial: @escaping @Sendable (String) -> Void
    ) async throws -> String? {
        if listening { throw Failure("already listening") }
        try await prepare()

        let requested = locale.map { Locale(identifier: $0) } ?? defaultLocale
        let resolved = await SpeechTranscriber.supportedLocale(equivalentTo: requested) ?? defaultLocale

        let transcriber = SpeechTranscriber(locale: resolved, preset: .progressiveTranscription)
        self.transcriber = transcriber

        guard let analyzerFormat else { throw Failure("no analyzer audio format") }

        let (stream, continuation) = AsyncStream<AnalyzerInput>.makeStream()
        let pump = AudioPump(analyzerFormat: analyzerFormat, continuation: continuation)
        self.pump = pump

        // The stream is handed to start() below. Passing it here as well would
        // iterate the same AsyncStream twice, which traps at runtime.
        let analyzer = SpeechAnalyzer(modules: [transcriber])
        let context = AnalysisContext()
        context.contextualStrings[.general] = [
            "Hey Jarvis", "Hey JARVIS", "JARVIS", "Parth",
            "arc reactor", "Ollama", "orchestrator",
            "weather", "London", "diagnostic", "systems online",
        ]
        try await analyzer.setContext(context)
        self.analyzer = analyzer

        listening = true
        defer { listening = false }

        do {
            try startCapture(pump: pump)
        } catch {
            continuation.finish()
            throw error
        }

        // Collect results concurrently so partials surface while audio flows
        let latest = TranscriptBox()
        let collector = Task { () -> String in
            var settled = ""
            for try await result in transcriber.results {
                let text = String(result.text.characters)
                    .trimmingCharacters(in: .whitespacesAndNewlines)
                if text.isEmpty { continue }
                if result.isFinal {
                    settled += (settled.isEmpty ? "" : " ") + text
                    latest.value = settled
                    onPartial(settled)
                } else {
                    let live = settled.isEmpty ? text : settled + " " + text
                    latest.value = live
                    onPartial(live)
                }
            }
            return settled
        }

        try await analyzer.start(inputSequence: stream)

        let finished = await waitForEndOfSpeech(
            timeout: timeout,
            pump: pump,
            transcript: latest,
            mode: mode
        )
        let snapshot = latest.value.trimmingCharacters(in: .whitespacesAndNewlines)
        stopCapture()
        continuation.finish()

        if finished == .timedOut { log("listen window elapsed") }

        let heardSpeech = pump.voicedSeconds >= AudioPump.minVoicedSeconds && !snapshot.isEmpty
        if finished == .cancelled || !heardSpeech {
            // A microphone hand-off, and a wake window containing no speech,
            // must not ask the analyzer to finalize an empty input sequence.
            // SpeechAnalyzer can remain wedged finalizing that sequence and then
            // reject every future turn as "already listening".
            await analyzer.cancelAndFinishNow()
            collector.cancel()
            self.analyzer = nil
            self.transcriber = nil
            self.pump = nil
            return nil
        }

        // Finalization is the last cost before JARVIS can start thinking, so it
        // is timed: a slow model here looks identical to a slow reply.
        let finalizeStarted = Date()
        try? await analyzer.finalizeAndFinishThroughEndOfInput()
        let finalized = ((try? await collector.value) ?? "")
            .trimmingCharacters(in: .whitespacesAndNewlines)
        log(String(
            format: "turn ended after %@ — finalized in %.0fms",
            finished == .silence ? "a trailing pause" : "\(finished)",
            Date().timeIntervalSince(finalizeStarted) * 1000
        ))

        self.analyzer = nil
        self.transcriber = nil
        self.pump = nil

        let cleaned = Self.cleanTranscript(finalized.isEmpty ? snapshot : finalized)
        return cleaned.isEmpty ? nil : cleaned
    }

    /// Keeps everything that was actually said, dropping only a stray trailing
    /// fragment. Finalizing completes the last word but sometimes appends a few
    /// invented ones; a real closing sentence is never this short next to a
    /// substantial utterance before it.
    private static func cleanTranscript(_ text: String) -> String {
        var sentences: [String] = []
        var current = ""
        for character in text {
            current.append(character)
            if ".?!".contains(character) {
                let trimmed = current.trimmingCharacters(in: .whitespacesAndNewlines)
                if !trimmed.isEmpty { sentences.append(trimmed) }
                current = ""
            }
        }
        let tail = current.trimmingCharacters(in: .whitespacesAndNewlines)
        if !tail.isEmpty { sentences.append(tail) }

        if sentences.count > 1, let last = sentences.last, last.count < 12 {
            let body = sentences.dropLast().joined(separator: " ")
            if body.count >= 16 { return body }
        }
        return sentences.joined(separator: " ")
    }

    // MARK: End-of-utterance

    private enum Outcome { case silence, timedOut, stopped, cancelled }

    private var stopRequested = false
    private var cancelRequested = false

    /// Ends the turn on a trailing pause rather than a fixed window, so a short
    /// answer doesn't leave the user waiting for the timeout to expire.
    private func waitForEndOfSpeech(
        timeout: Double,
        pump: AudioPump,
        transcript: TranscriptBox,
        mode: String?
    ) async -> Outcome {
        let started = Date()
        // Every millisecond here is dead air before JARVIS begins thinking, so
        // keep this tight, but slow/soft speakers need longer word gaps.
        // Kept below the pump's hangover so the audio outlives the decision.
        let silenceLimit = AudioPump.silenceLimit
        // Long enough for someone to collect their thoughts before speaking
        let leadIn = AudioPump.leadIn
        let spotting = mode == "wake"
        var lastTranscript = transcript.value
        var lastTranscriptChange = Date()

        while true {
            try? await Task.sleep(nanoseconds: 60_000_000)

            if cancelRequested {
                cancelRequested = false
                stopRequested = false
                return .cancelled
            }
            if stopRequested {
                stopRequested = false
                return .stopped
            }
            let elapsed = Date().timeIntervalSince(started)
            if elapsed > timeout { return .timedOut }

            let currentTranscript = transcript.value.trimmingCharacters(in: .whitespacesAndNewlines)
            if currentTranscript != lastTranscript {
                lastTranscript = currentTranscript
                lastTranscriptChange = Date()
            }

            // Require real speech energy AND a non-empty transcript before
            // accepting silence as end-of-turn. Ambient noise alone used to end
            // the window before the user had begun.
            let spoke = pump.voicedSeconds >= AudioPump.minVoicedSeconds
            let heard = !currentTranscript.isEmpty
            let quietFor = Date().timeIntervalSince(pump.lastVoiceAt)
            let transcriptQuiet = Date().timeIntervalSince(lastTranscriptChange)
            let looksComplete = currentTranscript.last.map { ".?!".contains($0) } ?? false
            let silenceNeeded = looksComplete ? AudioPump.silenceLimitComplete : silenceLimit
            // End once voice and transcript have both settled. Do not require a
            // long stacked wait — that left ~5s of dead air after short commands.
            if spoke && heard && quietFor > silenceNeeded && transcriptQuiet > AudioPump.transcriptSettle {
                return .silence
            }
            // Wake spotting must not tear the analyzer down every few seconds of
            // quiet — that gap is where "hey Jarvis" was being lost.
            if !spotting && !spoke && elapsed > leadIn { return .silence }
        }
    }

    func requestStop() {
        stopRequested = true
    }

    func requestCancel() {
        cancelRequested = true
        stopRequested = false
    }

    // MARK: Audio

    private func startCapture(pump: AudioPump) throws {
        let input = engine.inputNode
        let inputFormat = input.outputFormat(forBus: 0)
        guard inputFormat.sampleRate > 0 else { throw Failure("no usable audio input device") }

        pump.prepare(inputFormat: inputFormat)

        // Fed straight through on the audio thread to preserve buffer order
        input.installTap(onBus: 0, bufferSize: 2048, format: inputFormat) { buffer, _ in
            pump.handle(buffer: buffer)
        }

        engine.prepare()
        try engine.start()
    }

    private func stopCapture() {
        engine.inputNode.removeTap(onBus: 0)
        engine.stop()
    }
}

struct Failure: LocalizedError {
    let message: String
    init(_ message: String) { self.message = message }
    var errorDescription: String? { message }
}

/// Thread-safe holder for the latest partial transcript, so the end-of-speech
/// watcher can refuse to hang up before anything has actually been recognized.
final class TranscriptBox: @unchecked Sendable {
    private let lock = NSLock()
    private var storage = ""
    var value: String {
        get { lock.lock(); defer { lock.unlock() }; return storage }
        set { lock.lock(); defer { lock.unlock() }; storage = newValue }
    }
}

// MARK: - Socket server

/// Minimal newline-delimited JSON server over a Unix domain socket. Network
/// framework has no first-class Unix socket listener, so this uses POSIX calls.
final class SocketServer {
    private let path: String
    private let recognizer: Recognizer
    private var listenerFD: Int32 = -1

    init(path: String, recognizer: Recognizer) {
        self.path = path
        self.recognizer = recognizer
    }

    func start() throws {
        unlink(path)
        try FileManager.default.createDirectory(
            at: URL(fileURLWithPath: path).deletingLastPathComponent(),
            withIntermediateDirectories: true
        )

        listenerFD = socket(AF_UNIX, SOCK_STREAM, 0)
        guard listenerFD >= 0 else { throw Failure("socket() failed: \(errno)") }

        var address = sockaddr_un()
        address.sun_family = sa_family_t(AF_UNIX)
        let maxPath = MemoryLayout.size(ofValue: address.sun_path) - 1
        guard path.utf8.count <= maxPath else { throw Failure("socket path too long") }
        _ = withUnsafeMutablePointer(to: &address.sun_path) { pointer in
            path.withCString { source in
                strncpy(UnsafeMutableRawPointer(pointer).assumingMemoryBound(to: CChar.self), source, maxPath)
            }
        }

        let size = socklen_t(MemoryLayout<sockaddr_un>.size)
        let bound = withUnsafePointer(to: &address) { pointer in
            pointer.withMemoryRebound(to: sockaddr.self, capacity: 1) { bind(listenerFD, $0, size) }
        }
        guard bound == 0 else { throw Failure("bind() failed: \(errno)") }
        guard listen(listenerFD, 8) == 0 else { throw Failure("listen() failed: \(errno)") }

        // Only the user needs access
        chmod(path, 0o600)
        log("listening on \(path)")

        Thread.detachNewThread { [weak self] in self?.acceptLoop() }
    }

    private func acceptLoop() {
        while true {
            let clientFD = accept(listenerFD, nil, nil)
            if clientFD < 0 {
                if errno == EINTR { continue }
                log("accept() failed: \(errno)")
                return
            }
            Thread.detachNewThread { [weak self] in self?.serve(clientFD) }
        }
    }

    private func serve(_ clientFD: Int32) {
        defer { close(clientFD) }
        var pending = Data()
        var buffer = [UInt8](repeating: 0, count: 4096)

        while true {
            let count = read(clientFD, &buffer, buffer.count)
            if count <= 0 { return }
            pending.append(contentsOf: buffer[0..<count])

            while let newline = pending.firstIndex(of: 0x0A) {
                let line = pending[pending.startIndex..<newline]
                pending = pending[(newline + 1)...]
                handle(line: Data(line), clientFD: clientFD)
            }
        }
    }

    private func send(_ fields: [String: Any], to clientFD: Int32) {
        let data = encodeLine(fields)
        data.withUnsafeBytes { raw in
            var offset = 0
            while offset < raw.count {
                let written = write(clientFD, raw.baseAddress!.advanced(by: offset), raw.count - offset)
                if written <= 0 { return }
                offset += written
            }
        }
    }

    private func handle(line: Data, clientFD: Int32) {
        guard let command = try? JSONDecoder().decode(Command.self, from: line) else {
            send(["type": "error", "reason": "malformed command"], to: clientFD)
            return
        }

        switch command.command {
        case "ping":
            let semaphore = DispatchSemaphore(value: 0)
            Task {
                let ready = await recognizer.isPrepared
                let locale = await recognizer.localeIdentifier
                let listening = await recognizer.isListening
                send([
                    "type": "pong",
                    "ready": ready,
                    "listening": listening,
                    "locale": locale,
                ], to: clientFD)
                semaphore.signal()
            }
            semaphore.wait()

        case "stop":
            Task {
                await recognizer.requestStop()
                send(["type": "stopped"], to: clientFD)
            }

        case "cancel":
            Task {
                await recognizer.requestCancel()
                send(["type": "cancelled"], to: clientFD)
            }

        case "listen":
            let semaphore = DispatchSemaphore(value: 0)
            Task {
                do {
                    let transcript = try await recognizer.listen(
                        timeout: command.timeout ?? 12,
                        locale: command.locale,
                        mode: command.mode
                    ) { [weak self] partial in
                        self?.send(["type": "partial", "transcript": partial], to: clientFD)
                    }
                    if let transcript {
                        send(["type": "final", "transcript": transcript], to: clientFD)
                    } else {
                        send(["type": "error", "reason": "no speech detected"], to: clientFD)
                    }
                } catch {
                    send(["type": "error", "reason": error.localizedDescription], to: clientFD)
                }
                semaphore.signal()
            }
            semaphore.wait()

        default:
            send(["type": "error", "reason": "unknown command \(command.command)"], to: clientFD)
        }
    }
}

// MARK: - Entry point

func argument(_ name: String) -> String? {
    let args = CommandLine.arguments
    guard let index = args.firstIndex(of: name), index + 1 < args.count else { return nil }
    return args[index + 1]
}

/// One-shot HID typing for Spotify (and similar). Must run *before* the listen
/// socket or microphone come up so a second instance cannot steal STT.
///
/// Tahoe blocks `osascript` keystrokes (error 1002). CGEvent from this signed
/// bundle is the working path; Accessibility is granted once to JarvisListen.
func typeIntoFrontApp(text: String, submits: Int, down: Int) -> Int32 {
    if !AXIsProcessTrusted() {
        log("type: Accessibility not granted for JarvisListen")
        FileHandle.standardError.write(
            Data("accessibility not granted\n".utf8)
        )
        return 2
    }

    func postKey(_ code: CGKeyCode, flags: CGEventFlags, down: Bool) {
        guard let event = CGEvent(keyboardEventSource: nil, virtualKey: code, keyDown: down) else { return }
        event.flags = flags
        event.post(tap: .cghidEventTap)
    }

    func hotkey(_ code: CGKeyCode) {
        postKey(code, flags: .maskCommand, down: true)
        postKey(code, flags: .maskCommand, down: false)
        Thread.sleep(forTimeInterval: 0.04)
    }

    func typeUnicode(_ string: String) {
        for scalar in string.unicodeScalars {
            let value = UniChar(truncatingIfNeeded: scalar.value)
            var chars = [value]
            guard let down = CGEvent(keyboardEventSource: nil, virtualKey: 0, keyDown: true),
                  let up = CGEvent(keyboardEventSource: nil, virtualKey: 0, keyDown: false) else {
                continue
            }
            down.keyboardSetUnicodeString(stringLength: 1, unicodeString: &chars)
            up.keyboardSetUnicodeString(stringLength: 1, unicodeString: &chars)
            down.post(tap: .cghidEventTap)
            up.post(tap: .cghidEventTap)
            Thread.sleep(forTimeInterval: 0.012)
        }
    }

    Thread.sleep(forTimeInterval: 0.25)
    hotkey(37) // Cmd+L (Spotify Search — Edit menu; Cmd+K is wrong on current builds)
    Thread.sleep(forTimeInterval: 0.45)
    hotkey(0) // Cmd+A
    Thread.sleep(forTimeInterval: 0.08)
    typeUnicode(text)
    Thread.sleep(forTimeInterval: 1.35)
    if down > 0 {
        for _ in 0..<down {
            postKey(125, flags: [], down: true) // Down arrow — first search hit
            postKey(125, flags: [], down: false)
            Thread.sleep(forTimeInterval: 0.18)
        }
        Thread.sleep(forTimeInterval: 0.3)
    }
    if submits > 0 {
        for _ in 0..<submits {
            postKey(36, flags: [], down: true) // Return
            postKey(36, flags: [], down: false)
            Thread.sleep(forTimeInterval: 1.7)
        }
    }
    log("type: posted \(text.count) chars, \(down) down, \(submits) return(s)")
    return 0
}

/// Prompt for mic, speech, and Accessibility together, then write JSON and exit.
/// Does not open the listen socket or the microphone capture graph.
func runPermissionsProbe(prompt: Bool, outPath: String?) -> Int32 {
    func snapshot() -> (Bool, Bool, Bool) {
        (
            AVCaptureDevice.authorizationStatus(for: .audio) == .authorized,
            SFSpeechRecognizer.authorizationStatus() == .authorized,
            AXIsProcessTrusted()
        )
    }

    func writeStatus(_ mic: Bool, _ speech: Bool, _ accessibility: Bool) {
        let payload: [String: Any] = [
            "microphone": mic,
            "speech": speech,
            "accessibility": accessibility,
        ]
        let data = (try? JSONSerialization.data(withJSONObject: payload, options: [])) ?? Data("{}".utf8)
        if let outPath {
            do {
                try data.write(to: URL(fileURLWithPath: outPath))
            } catch {
                log("permissions: failed to write \(outPath): \(error.localizedDescription)")
            }
        }
    }

    var (micGranted, speechGranted, accessibility) = snapshot()
    writeStatus(micGranted, speechGranted, accessibility)

    if micGranted && speechGranted && accessibility {
        FileHandle.standardOutput.write(
            (try? JSONSerialization.data(withJSONObject: [
                "microphone": true,
                "speech": true,
                "accessibility": true,
            ])) ?? Data("{}".utf8)
        )
        FileHandle.standardOutput.write(Data("\n".utf8))
        log("permissions already granted — skipping prompts")
        return 0
    }

    if prompt {
        if !AXIsProcessTrusted() {
            let axKey = kAXTrustedCheckOptionPrompt.takeUnretainedValue() as String
            _ = AXIsProcessTrustedWithOptions([axKey: true] as CFDictionary)
        }
        if AVCaptureDevice.authorizationStatus(for: .audio) != .authorized {
            AVCaptureDevice.requestAccess(for: .audio) { _ in }
        }
        if SFSpeechRecognizer.authorizationStatus() == .notDetermined {
            SFSpeechRecognizer.requestAuthorization { _ in }
        }
    }

    let deadline = Date().addingTimeInterval(prompt ? 300 : 0.2)
    var lastWrite = Date.distantPast
    repeat {
        RunLoop.current.run(mode: .default, before: Date().addingTimeInterval(0.05))
        (micGranted, speechGranted, accessibility) = snapshot()
        if Date().timeIntervalSince(lastWrite) >= 0.4 {
            writeStatus(micGranted, speechGranted, accessibility)
            lastWrite = Date()
        }
        if !prompt || (micGranted && speechGranted && accessibility) { break }
    } while Date() < deadline

    (micGranted, speechGranted, accessibility) = snapshot()
    writeStatus(micGranted, speechGranted, accessibility)
    let payload: [String: Any] = [
        "microphone": micGranted,
        "speech": speechGranted,
        "accessibility": accessibility,
    ]
    let data = (try? JSONSerialization.data(withJSONObject: payload, options: [])) ?? Data("{}".utf8)
    FileHandle.standardOutput.write(data)
    FileHandle.standardOutput.write(Data("\n".utf8))
    log(
        "permissions mic=\(micGranted) speech=\(speechGranted) accessibility=\(accessibility)"
    )
    return (micGranted && speechGranted && accessibility) ? 0 : 1
}

// MARK: - Entry point

if let typeText = argument("--type") {
    let submits = Int(argument("--submit") ?? "2") ?? 2
    let down = Int(argument("--down") ?? "0") ?? 0
    exit(typeIntoFrontApp(text: typeText, submits: submits, down: down))
}

if CommandLine.arguments.contains("--permissions") {
    let application = NSApplication.shared
    application.setActivationPolicy(.accessory)
    let prompt = !CommandLine.arguments.contains("--status")
    if prompt {
        application.activate(ignoringOtherApps: true)
    }
    exit(runPermissionsProbe(prompt: prompt, outPath: argument("--out")))
}

let socketPath = argument("--socket")
    ?? NSString(string: "~/.jarvis/run/stt.sock").expandingTildeInPath
let localeIdentifier = argument("--locale")
    ?? ProcessInfo.processInfo.environment["JARVIS_STT_LOCALE"]
    ?? "en-GB"

// TCC resolves privacy usage descriptions through CFBundle, so the process must
// present itself as the surrounding .app rather than a bare executable.
let application = NSApplication.shared
application.setActivationPolicy(.accessory)

let recognizer = Recognizer(locale: Locale(identifier: localeIdentifier))
let server = SocketServer(path: socketPath, recognizer: recognizer)

do {
    try server.start()
} catch {
    log("fatal: \(error.localizedDescription)")
    exit(1)
}

// Warm permissions and the speech model now, not on the first utterance
Task {
    do {
        try await recognizer.prepare()
    } catch {
        log("preparation failed: \(error.localizedDescription)")
    }
}

// Exit with the session rather than lingering after the orchestrator stops
signal(SIGTERM) { _ in unlink(socketPath); exit(0) }
signal(SIGINT) { _ in unlink(socketPath); exit(0) }

RunLoop.main.run()
