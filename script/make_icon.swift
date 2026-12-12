// Usage: swift script/make_icon.swift path/to/AppIcon.icns
import AppKit

private let space = CGColorSpace(name: CGColorSpace.sRGB)!
private func color(_ rgb: Int, _ alpha: CGFloat = 1) -> CGColor {
    let components = [16, 8, 0].map { CGFloat((rgb >> $0) & 255) / 255 }
    return CGColor(colorSpace: space, components: components + [alpha])!
}

private func bitmap(_ side: Int) -> CGContext {
    CGContext(data: nil, width: side, height: side, bitsPerComponent: 8, bytesPerRow: 0,
              space: space, bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
}

private extension CGMutablePath {
    func move(_ x: CGFloat, _ y: CGFloat) { move(to: CGPoint(x: x, y: y)) }
    func line(_ x: CGFloat, _ y: CGFloat) { addLine(to: CGPoint(x: x, y: y)) }
    func curve(_ x1: CGFloat, _ y1: CGFloat, _ x2: CGFloat, _ y2: CGFloat, _ x: CGFloat, _ y: CGFloat) {
        addCurve(to: CGPoint(x: x, y: y), control1: CGPoint(x: x1, y: y1), control2: CGPoint(x: x2, y: y2))
    }
}

private func drawIcon() -> CGImage {
    let c = bitmap(1024)
    c.translateBy(x: 0, y: 1024)
    c.scaleBy(x: 1, y: -1)

    func shade(_ path: CGPath, _ colors: [Int], from: CGPoint, to: CGPoint) {
        c.saveGState()
        c.addPath(path)
        c.clip()
        let gradient = CGGradient(colorsSpace: space, colors: colors.map { color($0) } as CFArray, locations: nil)!
        c.drawLinearGradient(gradient, start: from, end: to, options: [.drawsBeforeStartLocation, .drawsAfterEndLocation])
        c.restoreGState()
    }

    func fill(_ path: CGPath, _ tint: CGColor, shadow: CGFloat = 0) {
        c.saveGState()
        if shadow > 0 {
            c.setShadow(offset: CGSize(width: 0, height: -shadow / 2), blur: shadow, color: color(0x001e31, 0.55))
        }
        c.setFillColor(tint)
        c.addPath(path)
        c.fillPath()
        c.restoreGState()
    }

    // The macOS icon grid leaves 100 pt of clear space on each edge.
    let tile = CGMutablePath()
    tile.move(370, 100)
    tile.line(654, 100); tile.curve(852, 100, 924, 172, 924, 370)
    tile.line(924, 654); tile.curve(924, 852, 852, 924, 654, 924)
    tile.line(370, 924); tile.curve(172, 924, 100, 852, 100, 654)
    tile.line(100, 370); tile.curve(100, 172, 172, 100, 370, 100)
    fill(tile, color(0x004459), shadow: 20)
    shade(tile, [0x3ad9bd, 0x009698, 0x00415f], from: CGPoint(x: 280, y: 100), to: CGPoint(x: 680, y: 924))
    c.addPath(tile)
    c.clip()
    c.setStrokeColor(color(0xd4ffef, 0.26))
    c.setLineWidth(10)
    c.addPath(tile)
    c.strokePath()

    // Mirror one side around the spine. The shadowed bottom leaves fan out
    // beyond the top page, keeping a readable silhouette at small sizes.
    for mirror in [false, true] {
        c.saveGState()
        if mirror {
            c.translateBy(x: 1024, y: 0)
            c.scaleBy(x: -1, y: 1)
        }
        let leaves = CGMutablePath()
        leaves.move(512, 555)
        leaves.curve(447, 498, 360, 469, 231, 472)
        leaves.curve(210, 472, 202, 481, 202, 501)
        leaves.line(202, 731)
        leaves.curve(202, 750, 213, 758, 234, 755)
        leaves.curve(337, 738, 396, 736, 485, 784)
        leaves.curve(493, 788, 503, 791, 512, 791)
        leaves.closeSubpath()
        fill(leaves, color(0x075774), shadow: 30)
        shade(leaves, [0xfff6df, 0xc0e2d7, 0xc1d1b9, 0x759995],
              from: CGPoint(x: 200, y: 670), to: CGPoint(x: 509, y: 650))

        let page = CGMutablePath()
        page.move(512, 542)
        page.curve(458, 480, 384, 423, 277, 408)
        page.curve(256, 405, 247, 414, 247, 431)
        page.line(247, 655)
        page.curve(247, 677, 253, 684, 275, 686)
        page.curve(367, 692, 445, 715, 512, 779)
        page.closeSubpath()
        fill(page, color(0xfaf9ea), shadow: 12)
        shade(page, mirror ? [0xfff9e6, 0xffffff, 0xfff7da, 0xe9dfbf] : [0xffffff, 0xfffff1, 0xfff8dc, 0xd9cda7],
              from: CGPoint(x: 305, y: 568), to: CGPoint(x: 515, y: 558))
        c.restoreGState()
    }

    // Faceted guiding star.
    let star = CGMutablePath()
    star.move(502, 212)
    star.curve(505, 198, 519, 198, 522, 212)
    star.curve(543, 301, 556, 316, 636, 339)
    star.curve(650, 343, 650, 357, 636, 361)
    star.curve(556, 384, 543, 399, 522, 488)
    star.curve(519, 502, 505, 502, 502, 488)
    star.curve(481, 399, 468, 384, 388, 361)
    star.curve(374, 357, 374, 343, 388, 339)
    star.curve(468, 316, 481, 301, 502, 212)
    fill(star, color(0xffce46), shadow: 16)
    shade(star, [0xffffcb, 0xffdb5d, 0xffa320], from: CGPoint(x: 480, y: 225), to: CGPoint(x: 544, y: 456))
    c.addPath(star)
    c.clip()
    let glint = CGMutablePath()
    glint.move(512, 350); glint.line(361, 350); glint.line(512, 192)
    glint.line(512, 350); glint.line(663, 350); glint.line(512, 508)
    fill(glint, color(0xfffdeb, 0.53))
    return c.makeImage()!
}

guard CommandLine.arguments.count == 2 else {
    fatalError("Usage: swift script/make_icon.swift path/to/AppIcon.icns")
}
let destination = URL(fileURLWithPath: CommandLine.arguments[1])
// Every modern ICNS representation is a PNG inside a tagged, length-prefixed
// chunk. Writing the container directly also works in headless builds.
func chunk(_ tag: String, _ contents: Data) -> Data {
    var data = Data(tag.utf8)
    withUnsafeBytes(of: UInt32(contents.count + 8).bigEndian) { data.append(contentsOf: $0) }
    data.append(contents)
    return data
}

let master = drawIcon()
var representations = Data()
for (size, standard, retina) in [(16, "icp4", "ic11"), (32, "icp5", "ic12"), (128, "ic07", "ic13"),
                                 (256, "ic08", "ic14"), (512, "ic09", "ic10")] {
    for (pixels, tag) in [(size, standard), (size * 2, retina)] {
        let context = bitmap(pixels)
        context.interpolationQuality = .high
        context.draw(master, in: CGRect(x: 0, y: 0, width: pixels, height: pixels))
        let image = NSBitmapImageRep(cgImage: context.makeImage()!)
        let png = image.representation(using: .png, properties: [:])!
        representations.append(chunk(tag, png))
    }
}
try chunk("icns", representations).write(to: destination, options: .atomic)
