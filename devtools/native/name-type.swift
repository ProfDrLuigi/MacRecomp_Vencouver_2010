import AppKit
import CoreGraphics

guard CommandLine.arguments.count == 3,
      let pid = Int32(CommandLine.arguments[1]),
      let app = NSRunningApplication(processIdentifier: pid),
      app.localizedName?.contains("Vancouver") == true else { exit(64) }
let symbols = Array(CommandLine.arguments[2].utf16)
app.activate()
Thread.sleep(forTimeInterval: 0.25)
for down in [true, false] {
    guard let event = CGEvent(keyboardEventSource: nil, virtualKey: 0, keyDown: down) else { exit(1) }
    event.flags = .maskCommand
    event.postToPid(pid)
}
for down in [true, false] {
    guard let event = CGEvent(keyboardEventSource: nil, virtualKey: 0, keyDown: down) else { exit(1) }
    symbols.withUnsafeBufferPointer {
        event.keyboardSetUnicodeString(stringLength: $0.count, unicodeString: $0.baseAddress)
    }
    event.postToPid(pid)
}
