// 生成应用图标：深石板底、一圈一点（和菜单栏的图形一致）。用法：swift icon.swift <输出目录>
import AppKit
let dir = URL(fileURLWithPath: CommandLine.arguments[1]).appendingPathComponent("AppIcon.iconset")
try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
for (size, name) in [(16,"icon_16x16"),(32,"icon_16x16@2x"),(32,"icon_32x32"),(64,"icon_32x32@2x"),(128,"icon_128x128"),(256,"icon_128x128@2x"),(256,"icon_256x256"),(512,"icon_256x256@2x"),(512,"icon_512x512"),(1024,"icon_512x512@2x")] {
    let rep = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: size, pixelsHigh: size, bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
    NSGraphicsContext.saveGraphicsState()
    NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)
    let s = CGFloat(size) / 1024
    NSGraphicsContext.current!.cgContext.scaleBy(x: s, y: s)
    let card = NSBezierPath(roundedRect: NSRect(x: 100, y: 100, width: 824, height: 824), xRadius: 185, yRadius: 185)
    NSGradient(starting: NSColor(srgbRed: 0.24, green: 0.30, blue: 0.40, alpha: 1), ending: NSColor(srgbRed: 0.13, green: 0.17, blue: 0.23, alpha: 1))!.draw(in: card, angle: -90)
    let paper = NSColor(srgbRed: 0.95, green: 0.93, blue: 0.88, alpha: 1)
    paper.setStroke()
    let ring = NSBezierPath(ovalIn: NSRect(x: 292, y: 292, width: 440, height: 440)); ring.lineWidth = 46; ring.stroke()
    paper.setFill()
    NSBezierPath(ovalIn: NSRect(x: 432, y: 432, width: 160, height: 160)).fill()
    NSGraphicsContext.restoreGraphicsState()
    try rep.representation(using: .png, properties: [:])!.write(to: dir.appendingPathComponent(name + ".png"))
}
