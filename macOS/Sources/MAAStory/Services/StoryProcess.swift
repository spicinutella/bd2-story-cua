import Foundation

struct StoryEvent: Decodable {
    let token: String
    let event: String
    let name: String?
    let maxSteps: Int?
    let step: Int?
    let service: String?
    let status: String?
    let message: String?
    let reason: String?

    static func parse(_ line: String, token: String) -> Self? {
        guard line.hasPrefix("@@BD2 "), !token.isEmpty,
              let value = try? JSONDecoder().decode(Self.self, from: Data(line.dropFirst(6).utf8)),
              value.token == token else { return nil }
        return value
    }
}

/// One owned child at a time. Read complete UTF-8 lines on a background queue,
/// and deliver the exit code only after consuming the last event on the pipe.
@MainActor
final class StoryProcess {
    private let task = Process()
    private let input = Pipe()
    private let token = UUID().uuidString

    func run(python: URL, root: URL, arguments: [String], gui: Bool, modelEnvironment: [String: String] = [:],
             calibratedSize: String? = nil,
             onLine: @escaping @MainActor (String, StoryEvent?) -> Void,
             onExit: @escaping @MainActor (Int32) -> Void) throws {
        let output = Pipe()
        task.executableURL = python
        task.currentDirectoryURL = root
        task.arguments = arguments
        var env = ProcessInfo.processInfo.environment
        for key in ["_BD2_HOTFIX_REMAINING", "BD2_STORY_GUI", "BD2_STORY_GUI_TOKEN", "BD2_CALIBRATED_SIZE"] {
            env.removeValue(forKey: key)
        }
        env["PYTHONIOENCODING"] = "utf-8"
        if gui {
            env.merge(modelEnvironment) { _, new in new }
            // Only a live session may supply its verified pixel dimensions.
            env["BD2_CALIBRATED_SIZE"] = calibratedSize
            env["BD2_STORY_GUI"] = "1"
            env["BD2_STORY_GUI_TOKEN"] = token
        }
        task.environment = env
        task.standardInput = input
        task.standardOutput = output
        task.standardError = output
        try task.run()
        let reader = output.fileHandleForReading
        DispatchQueue.global(qos: .userInitiated).async { [task, token] in
            var buffer = Data()
            func emit(_ bytes: Data) {
                let line = String(decoding: bytes, as: UTF8.self)
                let event = StoryEvent.parse(line, token: token)
                DispatchQueue.main.async { onLine(line, event) }
            }
            while true {
                // A fixed-length read can block on a live pipe until 16 KB has accumulated.
                let data = reader.availableData
                guard !data.isEmpty else { break }
                buffer.append(data)
                while let newline = buffer.firstIndex(of: 10) {
                    emit(buffer[..<newline])
                    buffer.removeSubrange(...newline)
                }
                if buffer.count > 256 * 1024 { emit(buffer); buffer.removeAll() }
            }
            if !buffer.isEmpty { emit(buffer) }
            task.waitUntilExit()
            let code = task.terminationStatus
            DispatchQueue.main.async { onExit(code) }
        }
    }

    func send(_ command: String) throws {
        try input.fileHandleForWriting.write(contentsOf: Data((command + "\n").utf8))
    }

    func stop() {
        guard task.isRunning else { return }
        task.interrupt()
        try? input.fileHandleForWriting.close()
        // A native capture call may ignore Python's pending SIGINT.
        DispatchQueue.main.asyncAfter(deadline: .now() + 4) { [task] in
            if task.isRunning { task.terminate() }
        }
    }
}
