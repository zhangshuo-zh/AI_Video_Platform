import AppKit

// Draw at every iconset resolution, with an inset matching a macOS rounded tile.
let folder = URL(fileURLWithPath: CommandLine.arguments[1])
for size in [16, 32, 128, 256, 512] {
  for factor in [1, 2] {
    let pixels = size * factor
    let rep = NSBitmapImageRep(
      bitmapDataPlanes: nil, pixelsWide: pixels, pixelsHigh: pixels,
      bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true, isPlanar: false,
      colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
    NSGraphicsContext.saveGraphicsState()
    let graphics = NSGraphicsContext(bitmapImageRep: rep)!
    NSGraphicsContext.current = graphics
    let scale = CGFloat(pixels) / 1024
    graphics.cgContext.scaleBy(x: scale, y: scale)
    let tile = NSBezierPath(
      roundedRect: NSRect(x: 100, y: 100, width: 824, height: 824),
      xRadius: 186, yRadius: 186)
    NSGradient(
      starting: NSColor(red: 0.03, green: 0.18, blue: 0.26, alpha: 1),
      ending: NSColor(red: 0.07, green: 0.68, blue: 0.57, alpha: 1))!
      .draw(in: tile, angle: 60)
    let frame = NSBezierPath(
      roundedRect: NSRect(x: 237, y: 294, width: 550, height: 394),
      xRadius: 66, yRadius: 66)
    NSColor.white.setStroke()
    frame.lineWidth = 44
    frame.stroke()
    let play = NSBezierPath()
    play.move(to: NSPoint(x: 460, y: 574))
    play.line(to: NSPoint(x: 594, y: 491))
    play.line(to: NSPoint(x: 460, y: 408))
    play.close()
    play.lineWidth = 46
    play.lineJoinStyle = .round
    NSColor.white.setFill()
    play.fill()
    play.stroke()
    // A small glint interrupts the upper right of the viewfinder.
    let glint = NSBezierPath()
    glint.move(to: NSPoint(x: 735, y: 843))
    glint.curve(
      to: NSPoint(x: 877, y: 701), controlPoint1: NSPoint(x: 756, y: 729),
      controlPoint2: NSPoint(x: 766, y: 721))
    glint.curve(
      to: NSPoint(x: 735, y: 559), controlPoint1: NSPoint(x: 766, y: 681),
      controlPoint2: NSPoint(x: 756, y: 673))
    glint.curve(
      to: NSPoint(x: 593, y: 701), controlPoint1: NSPoint(x: 714, y: 673),
      controlPoint2: NSPoint(x: 704, y: 681))
    glint.curve(
      to: NSPoint(x: 735, y: 843), controlPoint1: NSPoint(x: 704, y: 721),
      controlPoint2: NSPoint(x: 714, y: 729))
    glint.close()
    NSColor(red: 0.99, green: 0.83, blue: 0.44, alpha: 1).setFill()
    NSColor(red: 0.055, green: 0.49, blue: 0.45, alpha: 1).setStroke()
    glint.lineJoinStyle = .round
    glint.lineWidth = 35
    glint.stroke()
    glint.fill()
    NSGraphicsContext.restoreGraphicsState()
    let file = "icon_\(size)x\(size)" + (factor == 2 ? "@2x" : "") + ".png"
    try rep.representation(using: .png, properties: [:])!
      .write(to: folder.appendingPathComponent(file))
  }
}
