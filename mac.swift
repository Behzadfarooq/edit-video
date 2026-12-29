// What macOS 26 and later can do by itself, for edit.py: nothing to download, and nothing leaves the computer.
//   words <sound file> <language> [names that will come up…]   each word: start, end, word
//   read                                                       the writing on each picture named on standard input: number of the picture, left, top, width, height, text
import AVFoundation
import Speech
import Vision

@main struct Mac {
    static func main() async throws {
        let given = Array(CommandLine.arguments.dropFirst())
        if given.first == "words" { try await words(given[1], given[2], Array(given.dropFirst(3))) } else { try read() }
    }

    static func words(_ path: String, _ language: String, _ names: [String]) async throws {
        guard let locale = await SpeechTranscriber.supportedLocale(equivalentTo: Locale(identifier: language)) else {
            let known = await SpeechTranscriber.supportedLocales.map { $0.identifier(.bcp47) }.sorted().joined(separator: " ")
            FileHandle.standardError.write(Data("macOS does not know the language \(language). It knows: \(known)\n".utf8))
            exit(3)
        }
        let transcriber = SpeechTranscriber(locale: locale, transcriptionOptions: [], reportingOptions: [], attributeOptions: [.audioTimeRange])
        if let missing = try await AssetInventory.assetInstallationRequest(supporting: [transcriber]) { try await missing.downloadAndInstall() }
        let analyzer = SpeechAnalyzer(modules: [transcriber])
        let context = AnalysisContext()
        context.contextualStrings[.general] = names
        try await analyzer.setContext(context)
        let listening = Task {
            for try await result in transcriber.results {
                for run in result.text.runs {
                    let word = String(result.text[run.range].characters).trimmingCharacters(in: .whitespacesAndNewlines)
                    if let time = run.audioTimeRange, !word.isEmpty { print(String(format: "%.2f\t%.2f\t", time.start.seconds, time.end.seconds) + word) }
                }
            }
        }
        let file = try AVAudioFile(forReading: URL(fileURLWithPath: path))
        if let last = try await analyzer.analyzeSequence(from: file) { try await analyzer.finalizeAndFinish(through: last) } else { await analyzer.cancelAndFinishNow() }
        try await listening.value
    }

    static func read() throws {
        var number = 0
        while let path = readLine() {
            try autoreleasepool {
                let request = VNRecognizeTextRequest()
                request.usesLanguageCorrection = false   // names, addresses and keys as they are
                request.automaticallyDetectsLanguage = true
                let handler = VNImageRequestHandler(url: URL(fileURLWithPath: path))
                try handler.perform([request])
                for found in request.results ?? [] {
                    guard let text = found.topCandidates(1).first?.string else { continue }
                    let b = found.boundingBox   // parts of the picture, counted from the bottom
                    print(String(format: "%d\t%.5f\t%.5f\t%.5f\t%.5f\t", number, b.minX, 1 - b.maxY, b.width, b.height) + text)
                }
            }
            number += 1
        }
    }
}
