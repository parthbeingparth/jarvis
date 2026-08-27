import Foundation
import AVFoundation
import Speech

actor SpeechPipeline {
    private let orchestratorURL = URL(string: "ws://127.0.0.1:8765/ws")!
    private var webSocketTask: URLSessionWebSocketTask?
    private let synthesizer = AVSpeechSynthesizer()
    private var recognitionRequest: SFSpeechAudioBufferRecognitionRequest?
    private var recognitionTask: SFSpeechRecognitionTask?
    private let audioEngine = AVAudioEngine()
    private let speechRecognizer = SFSpeechRecognizer(locale: Locale(identifier: "en-GB"))
    private var isListening = false

    func start() async {
        await requestPermissions()
        await connectWebSocket()
        await startWakeWordLoop()
    }

    private func requestPermissions() async {
        await withCheckedContinuation { (cont: CheckedContinuation<Void, Never>) in
            SFSpeechRecognizer.requestAuthorization { status in
                print("Speech authorization: \(status.rawValue)")
                cont.resume()
            }
        }
        AVCaptureDevice.requestAccess(for: .audio) { granted in
            print("Microphone access: \(granted)")
        }
    }

    private func connectWebSocket() async {
        let session = URLSession(configuration: .default)
        webSocketTask = session.webSocketTask(with: orchestratorURL)
        webSocketTask?.resume()

        let connectMsg = ["type": "voice_connect", "client": "voice"]
        if let data = try? JSONSerialization.data(withJSONObject: connectMsg),
           let str = String(data: data, encoding: .utf8) {
            try? await webSocketTask?.send(.string(str))
        }

        Task { await receiveMessages() }
    }

    private func receiveMessages() async {
        guard let task = webSocketTask else { return }
        do {
            while true {
                let message = try await task.receive()
                if case .string(let text) = message,
                   let data = text.data(using: .utf8),
                   let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any] {
                    await handleMessage(json)
                }
            }
        } catch {
            print("WebSocket error: \(error)")
            try? await Task.sleep(nanoseconds: 3_000_000_000)
            await connectWebSocket()
        }
    }

    private func handleMessage(_ msg: [String: Any]) async {
        guard let type = msg["type"] as? String else { return }
        switch type {
        case "chat_response":
            if let response = msg["response"] as? String {
                await speak(response)
            }
        default:
            break
        }
    }

    private func startWakeWordLoop() async {
        print("Listening for wake word: 'Hey Jarvis'")
        isListening = true
    }

    func startRecognition() async {
        guard let recognizer = speechRecognizer, recognizer.isAvailable else { return }

        recognitionRequest = SFSpeechAudioBufferRecognitionRequest()
        guard let request = recognitionRequest else { return }
        request.shouldReportPartialResults = true

        let inputNode = audioEngine.inputNode
        let format = inputNode.outputFormat(forBus: 0)

        inputNode.installTap(onBus: 0, bufferSize: 1024, format: format) { buffer, _ in
            request.append(buffer)
        }

        audioEngine.prepare()
        try? audioEngine.start()

        recognitionTask = recognizer.recognitionTask(with: request) { [weak self] result, error in
            guard let result = result, result.isFinal else { return }
            let transcript = result.bestTranscription.formattedString
            Task { await self?.sendTranscript(transcript) }
        }
    }

    private func sendTranscript(_ text: String) async {
        let msg: [String: Any] = ["type": "transcript", "text": text, "partial": false]
        guard let data = try? JSONSerialization.data(withJSONObject: msg),
              let str = String(data: data, encoding: .utf8) else { return }
        try? await webSocketTask?.send(.string(str))

        let chatMsg: [String: Any] = ["type": "chat", "message": text]
        if let chatData = try? JSONSerialization.data(withJSONObject: chatMsg),
           let chatStr = String(data: chatData, encoding: .utf8) {
            try? await webSocketTask?.send(.string(chatStr))
        }
    }

    private func speak(_ text: String) async {
        let utterance = AVSpeechUtterance(string: text)
        utterance.voice = AVSpeechSynthesisVoice(language: "en-GB")
        utterance.rate = 0.48
        synthesizer.speak(utterance)
    }
}
