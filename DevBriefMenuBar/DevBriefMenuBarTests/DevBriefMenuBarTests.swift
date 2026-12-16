//
//  DevBriefMenuBarTests.swift
//  DevBriefMenuBarTests
//
//  Created by Maneesh on 19/10/2026.
//

import Testing
@testable import DevBriefMenuBar

struct DevBriefMenuBarTests {

    @Test func parsesMultipleEntries() {
        let out = "=== 2026-10-16 | a | /r/a ===\nOne\n\n=== 2026-10-15 | b | /r/b ===\nTwo\n\n"
        let e = DevBriefCLI.parseLogOutput(out)
        #expect(e.count == 2)
        #expect(e[0].project == "a" && e[0].text == "One" && e[0].repoRoot == "/r/a")
        #expect(e[1].date == "2026-10-15" && e[1].text == "Two")
    }

    @Test func keepsBlankLinesInsideBrief() {
        let out = "=== 2026-10-16 | a | /r/a ===\nPara 1\n\nPara 2\n\n=== 2026-10-15 | b | /r/b ===\nX\n"
        let e = DevBriefCLI.parseLogOutput(out)
        #expect(e.count == 2)
        #expect(e[0].text == "Para 1\n\nPara 2")
    }

    @Test func skipsMalformedHeader() {
        let out = "=== 2026-10-16 | only-two ===\nlost\n\n=== 2026-10-15 | b | /r/b ===\nOK\n"
        let e = DevBriefCLI.parseLogOutput(out)
        #expect(e.count == 1)
        #expect(e[0].project == "b")
    }

    @Test func noEntries() {
        #expect(DevBriefCLI.parseLogOutput("(no entries)\n").isEmpty)
        #expect(DevBriefCLI.parseLogOutput("").isEmpty)
    }

    @Test func parsesSources() {
        let r = DevBriefCLI.parseSources("[x] claude\n[ ] codex\nnoise\n  [x] copilot\n")
        #expect(r == ["claude": true, "codex": false, "copilot": true])
    }
}
