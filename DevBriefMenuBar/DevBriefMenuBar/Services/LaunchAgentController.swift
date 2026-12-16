import Foundation

enum LaunchAgentError: Error, LocalizedError {
    case plistMissing
    case commandFailed(String)

    var errorDescription: String? {
        switch self {
        case .plistMissing:
            return "LaunchAgent plist not installed at ~/Library/LaunchAgents yet."
        case .commandFailed(let message):
            return "launchctl failed: \(message)"
        }
    }
}

enum LaunchAgentController {
    static let label = "com.maneesh.devbrief.daily"

    static var plistPath: String {
        NSHomeDirectory() + "/Library/LaunchAgents/\(label).plist"
    }

    private static var domain: String { "gui/\(getuid())" }

    private static func launchctl(_ args: [String]) throws -> (status: Int32, err: String) {
        let process = Process()
        process.executableURL = URL(fileURLWithPath: "/bin/launchctl")
        process.arguments = args
        let outPipe = Pipe()
        let errPipe = Pipe()
        process.standardOutput = outPipe
        process.standardError = errPipe
        try process.run()
        let (_, errData) = DevBriefCLI.drain(process, outPipe, errPipe)
        return (process.terminationStatus, String(data: errData, encoding: .utf8) ?? "")
    }

    static func isLoaded() -> Bool {
        guard let result = try? launchctl(["print", "\(domain)/\(label)"]) else { return false }
        return result.status == 0
    }

    static func setLoaded(_ loaded: Bool) throws {
        guard FileManager.default.fileExists(atPath: plistPath) else {
            throw LaunchAgentError.plistMissing
        }
        let args = loaded
            ? ["bootstrap", domain, plistPath]
            : ["bootout", "\(domain)/\(label)"]
        let result = try launchctl(args)
        guard result.status == 0 else {
            throw LaunchAgentError.commandFailed(result.err)
        }
    }
}
