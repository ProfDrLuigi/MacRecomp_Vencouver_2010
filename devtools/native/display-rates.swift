import AppKit
import CoreGraphics

for screen in NSScreen.screens {
    guard let number = screen.deviceDescription[NSDeviceDescriptionKey("NSScreenNumber")] as? NSNumber else { continue }
    let display = CGDirectDisplayID(number.uint32Value)
    let active = CGDisplayCopyDisplayMode(display)?.refreshRate ?? 0
    print(screen.localizedName, "active:", active, "maximum:", screen.maximumFramesPerSecond)
}
