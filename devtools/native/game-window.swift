import CoreGraphics
import Foundation

guard let argument = CommandLine.arguments.dropFirst().first, let process = Int(argument) else { exit(64) }
let windows = CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID) as? [[String: Any]] ?? []
for window in windows {
    guard window[kCGWindowOwnerPID as String] as? Int == process,
          window[kCGWindowLayer as String] as? Int == 0,
          let id = window[kCGWindowNumber as String] as? Int,
          let bounds = window[kCGWindowBounds as String] as? [String: Double],
          (bounds["Width"] ?? 0) > 400,
          (bounds["Height"] ?? 0) > 300 else { continue }
    print(id)
    break
}
