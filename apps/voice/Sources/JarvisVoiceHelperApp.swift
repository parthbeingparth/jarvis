import Foundation
import AVFoundation
import Speech

@main
struct JarvisVoiceHelperApp {
    static func main() async {
        print("JARVIS Voice Helper starting…")
        let pipeline = SpeechPipeline()
        await pipeline.start()
        RunLoop.main.run()
    }
}
