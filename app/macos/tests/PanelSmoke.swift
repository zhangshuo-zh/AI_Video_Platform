import AppKit
import Foundation

/// Exercise the NSWindow and the real service client, intercepting browser dispatch.
@main @MainActor enum PanelSmoke {
  static func require(_ ok: Bool, _ reason: String) {
    if !ok {
      FileHandle.standardError.write(Data(("FAIL " + reason + "\n").utf8))
      exit(1)
    }
  }

  static func capture(_ window: NSWindow, _ url: URL) throws -> CGFloat {
    let view = window.contentView!
    view.layoutSubtreeIfNeeded()
    let bounds = view.bounds
    let bitmap = view.bitmapImageRepForCachingDisplay(in: bounds)!
    view.cacheDisplay(in: bounds, to: bitmap)
    try bitmap.representation(using: .png, properties: [:])!.write(to: url)
    return bounds.height
  }

  static func settle() async throws {
    try await Task.sleep(nanoseconds: 500_000_000)
  }

  static func main() {
    let app = NSApplication.shared
    app.setActivationPolicy(.accessory)
    let args = CommandLine.arguments
    let directory = URL(fileURLWithPath: args[2])
    if args.count > 3, let icon = NSImage(contentsOfFile: args[3]) {
      app.applicationIconImage = icon
    }
    let env = ProcessInfo.processInfo.environment
    let platform = Platform(
      script: URL(fileURLWithPath: args[1]),
      port: Int(env["FASTVIDEO_PORT"]!)!, initialLAN: false,
      environment: env)
    let suite = "local.launcher.smoke." + UUID().uuidString
    let defaults = UserDefaults(suiteName: suite)!
    var opened: [URL] = []
    let model = PanelModel(platform, defaults: defaults) {
      opened.append($0)
      return true
    }
    let delegate = AppDelegate(model: model)
    app.delegate = delegate
    Task { @MainActor in
      do {
        for _ in 0..<160 {
          try await settle()
          if !model.busy && model.status.state != "checking" { break }
        }
        require(model.status.running, model.status.message)
        let window = delegate.window!
        let pid = model.status.pid
        let local = URL(string: "http://127.0.0.1:\(platform.port)/")!
        require(opened == [local], "browser dispatch")
        require(
          Response(state: "running", message: "", port: 8000, url: "http://elsewhere:8000/")
            .localURL == nil, "external URL")
        try await settle()
        let height = try capture(window, directory.appendingPathComponent("启动器.png"))
        model.showLog = true
        await model.refreshLog()
        require(
          !model.logText.isEmpty && !model.logText.contains(env["FASTVIDEO_ADMIN_PASSWORD"]!),
          "API log")
        try await settle()
        let expanded = try capture(window, directory.appendingPathComponent("查看日志.png"))
        print("面板高度", height, "展开日志后", expanded)
        require(expanded > height + 145, "log clipping")
        model.showDirectory()
        require(opened.last?.lastPathComponent == "logs", "open log directory")
        model.showLog = false
        model.lan = true
        require(model.pendingChange, "network change without interrupt")
        model.lan = false
        model.autoOpen = false
        let restored = PanelModel(platform, defaults: defaults)
        require(!restored.lan && !restored.autoOpen, "persisted switches")
        await model.run("start")
        require(model.status.pid == pid && opened.count == 2, "reuse")
        await model.run("status", openWhenReady: true)
        require(opened.count == 3 && opened.last == local, "manual open")
        await model.run("stop")
        require(model.status.state == "stopped", model.status.message)
        await model.run("status", openWhenReady: true)
        require(opened.count == 3, "stopped URL")
        await model.run("restart")
        require(model.status.running && model.status.pid != pid && opened.count == 3, "restart")
        defaults.removePersistentDomain(forName: suite)
        print("原生面板及浏览器派发验证通过")
        app.terminate(nil)
      } catch {
        require(false, "\(error)")
      }
    }
    withExtendedLifetime(delegate) { app.run() }
  }
}
