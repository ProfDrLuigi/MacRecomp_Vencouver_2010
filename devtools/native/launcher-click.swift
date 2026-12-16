import AppKit
import CoreGraphics

guard CommandLine.arguments.count == 4, let pid = Int32(CommandLine.arguments[1]),
      let x = Double(CommandLine.arguments[2]), let y = Double(CommandLine.arguments[3]),
      let app = NSRunningApplication(processIdentifier: pid),
      (0...1).contains(x), (0...1).contains(y),
      let identifier = app.bundleIdentifier,
      ["org.pcnative.vancouver-2010", "org.pcnative.vancouver-2010.wrapper",
       "org.pcnative.vancouver-2010.diagnostic"].contains(identifier) else { exit(64) }
app.activate(options: [])
for _ in 0..<20 {
    if NSWorkspace.shared.frontmostApplication?.processIdentifier == pid { break }
    Thread.sleep(forTimeInterval: 0.1)
}
guard NSWorkspace.shared.frontmostApplication?.processIdentifier == pid,
      let windows = CGWindowListCopyWindowInfo(.optionOnScreenOnly, kCGNullWindowID) as? [[String: Any]],
      let window = windows.first(where: { ($0[kCGWindowOwnerPID as String] as? Int32) == pid &&
          ($0[kCGWindowLayer as String] as? Int) == 0 }),
      let bounds = window[kCGWindowBounds as String] as? NSDictionary,
      let rect = CGRect(dictionaryRepresentation: bounds) else { exit(65) }
let point = CGPoint(x: rect.minX + x * rect.width, y: rect.minY + y * rect.height)
for type in [CGEventType.mouseMoved, .leftMouseDown, .leftMouseUp] {
    guard NSWorkspace.shared.frontmostApplication?.processIdentifier == pid else { exit(65) }
    CGEvent(mouseEventSource: nil, mouseType: type, mouseCursorPosition: point, mouseButton: .left)?.post(tap: .cghidEventTap)
    Thread.sleep(forTimeInterval: 0.12)
}
