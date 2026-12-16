import AppKit
import CoreGraphics
import Foundation

guard CommandLine.arguments.count == 3, let pid = Int32(CommandLine.arguments[1]),
      let app = NSRunningApplication(processIdentifier: pid),
      app.localizedName?.contains("Vancouver") == true,
      let key = UInt16(CommandLine.arguments[2]) else { exit(64) }
app.activate(options: [])
Thread.sleep(forTimeInterval: 0.4)
for isDown in [true, false] {
    guard let event = CGEvent(keyboardEventSource: nil, virtualKey: key, keyDown: isDown) else { exit(1) }
    event.postToPid(pid)
    Thread.sleep(forTimeInterval: 0.15)
}
