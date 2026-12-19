import Foundation
import Vision
let dir = URL(fileURLWithPath: CommandLine.arguments[1])
for url in (try FileManager.default.contentsOfDirectory(at: dir, includingPropertiesForKeys: nil)).sorted(by: { $0.path < $1.path }) {
    let request = VNDetectFaceLandmarksRequest()
    let handler = VNImageRequestHandler(url: url)
    do { try handler.perform([request]) } catch { print(-1); continue }
    guard let faces = request.results, faces.count == 1,
          let contour = faces[0].landmarks?.innerLips, contour.pointCount >= 4 else {
        print(-1)
        continue
    }
    let pts = contour.normalizedPoints
    let xs = pts.map { $0.x }
    let ys = pts.map { $0.y }
    let width = xs.max()! - xs.min()!
    print(width > 0 ? Double((ys.max()! - ys.min()!) / width) : -1)
}
