import AppKit
import SwiftUI

@main
struct DevBriefMenuBarApp: App {
    init() {
        Self.quitIfAlreadyRunning()
    }

    var body: some Scene {
        MenuBarExtra("DevBrief", systemImage: "clock.badge.checkmark") {
            MenuContentView()
        }
        .menuBarExtraStyle(.window)
    }

    /// Bundle id is shared by every copy (e.g. /Applications and an unzipped
    /// download), so a second copy defers to the one already running.
    private static func quitIfAlreadyRunning() {
        guard let bundleID = Bundle.main.bundleIdentifier else { return }
        let me = ProcessInfo.processInfo.processIdentifier
        let others = NSRunningApplication.runningApplications(withBundleIdentifier: bundleID)
            .filter { $0.processIdentifier != me }
        guard !others.isEmpty else { return }
        exit(0)
    }
}
