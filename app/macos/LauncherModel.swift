import AppKit
import Foundation
import SwiftUI

/// Finder and Terminal go through run.sh. Never issue commands over the LAN.
struct Platform {
  let script: URL
  let port: Int
  let initialLAN: Bool
  let environment: [String: String]

  static func installed() -> Self {
    let info = Bundle.main.infoDictionary ?? [:]
    return Platform(
      script: URL(fileURLWithPath: info["PlatformScript"] as? String ?? "/missing/run.sh"),
      port: info["PlatformPort"] as? Int ?? 8000,
      initialLAN: info["PlatformLAN"] as? Bool ?? false,
      environment: ProcessInfo.processInfo.environment)
  }

  func request(_ operation: String, lan: Bool, port: Int, log: String? = nil) -> Response {
    guard script.isFileURL, FileManager.default.isExecutableFile(atPath: script.path) else {
      return .error("找不到可执行的 app/run.sh。移动工程后，请从新位置重新构建启动器。")
    }
    let process = Process()
    let pipe = Pipe()
    process.executableURL = URL(fileURLWithPath: "/bin/bash")
    process.arguments = [script.path, "control", operation] + (log.map { [$0] } ?? [])
    process.currentDirectoryURL = script.deletingLastPathComponent()
    var env = environment
    env["PATH"] =
      "\(env["HOME"] ?? "")/.local/bin:/opt/homebrew/bin:/usr/local/bin:"
      + (env["PATH"] ?? "/usr/bin:/bin:/usr/sbin:/sbin")
    env["FASTVIDEO_HOST"] = lan ? "0.0.0.0" : "127.0.0.1"
    env["FASTVIDEO_PORT"] = String(port)
    env["PYTHONUTF8"] = "1"
    process.environment = env
    process.standardInput = FileHandle.nullDevice
    process.standardError = FileHandle.nullDevice
    process.standardOutput = pipe
    do {
      try process.run()
      let data = pipe.fileHandleForReading.readDataToEndOfFile()
      process.waitUntilExit()
      let result = try JSONDecoder().decode(Response.self, from: data)
      if process.terminationStatus != 0 && result.state != "error" {
        return .error("控制命令未正常完成，请检查启动日志。")
      }
      return result
    } catch {
      return .error("未能运行平台脚本。请检查项目路径和 Python 环境。")
    }
  }
}

struct Response: Decodable {
  var state: String
  var message: String
  var host: String?
  var port: Int?
  var pid: Int?
  var url: String?
  var lan: [String]?
  var logDir: String?

  static func error(_ text: String) -> Self { Response(state: "error", message: text) }
  var running: Bool { state == "running" }
  var localURL: URL? {
    guard running, let address = url, let target = URL(string: address),
      target.scheme == "http", target.host == "127.0.0.1", target.port == port,
      target.user == nil, target.password == nil
    else { return nil }
    return target
  }
}

@MainActor final class PanelModel: ObservableObject {
  let platform: Platform
  let defaults: UserDefaults
  let openURL: (URL) -> Bool
  @Published var status = Response(state: "checking", message: "正在确认平台状态…")
  @Published var confirming = false
  @Published var confirmation = ""
  @Published var action = ""
  @Published var notice = ""
  @Published var logText = ""
  @Published var logName = "api"
  @Published var logging = false
  @Published var lan: Bool { didSet { defaults.set(lan, forKey: "lan") } }
  @Published var autoOpen: Bool { didSet { defaults.set(autoOpen, forKey: "autoOpen") } }
  @Published var showLog = false
  private var probing = false
  private var sequence = 0
  private var currentPort: Int

  init(
    _ platform: Platform, defaults: UserDefaults = .standard,
    openURL: @escaping (URL) -> Bool = { NSWorkspace.shared.open($0) }
  ) {
    self.platform = platform
    self.defaults = defaults
    self.openURL = openURL
    currentPort = platform.port
    defaults.register(defaults: ["lan": platform.initialLAN, "autoOpen": true])
    lan = defaults.bool(forKey: "lan")
    autoOpen = defaults.bool(forKey: "autoOpen")
  }

  var busy: Bool { !action.isEmpty }
  var pendingChange: Bool { status.running && (status.host == "0.0.0.0") != lan }
  var title: String {
    if busy { return ["start": "正在启动", "stop": "正在停止", "restart": "正在重启"][action] ?? "正在处理" }
    return [
      "running": "运行中", "stopped": "已停止", "error": "需要检查", "checking": "正在连接", "starting": "等待就绪",
    ][status.state] ?? "未知状态"
  }

  func run(_ command: String, openWhenReady: Bool = false) async {
    guard !busy else { return }
    let probe = command == "status"
    if probe && probing && !openWhenReady { return }
    sequence += 1
    let request = sequence
    if probe {
      probing = true
    } else {
      action = command
      notice = ""
    }
    let api = platform
    let network = lan
    let port = currentPort
    let reply = await Task.detached {
      api.request(command, lan: network, port: port)
    }.value
    guard sequence == request else { return }
    probing = false
    action = ""
    if probe && reply.state != status.state { notice = "" }
    status = reply
    if let actual = reply.port, reply.pid != nil { currentPort = actual }
    if reply.state == "error" && !probe { notice = reply.message }
    if reply.running && (openWhenReady || (!probe && autoOpen)) {
      if let url = reply.localURL {
        if !openURL(url) { notice = "平台已就绪，请复制本机地址在浏览器中打开。" }
      } else {
        notice = "地址并非本机回环地址，请核对监听配置后手动打开。"
      }
    }
    if !probe && showLog { await refreshLog() }
  }

  func refreshLog() async {
    guard !logging else { return }
    logging = true
    let name = logName
    let api = platform
    let network = lan
    let port = currentPort
    let result = await Task.detached {
      api.request("logs", lan: network, port: port, log: name)
    }.value
    logging = false
    if name == logName {
      logText = result.message.isEmpty ? "暂时没有日志" : result.message
    } else if showLog {
      await refreshLog()
    }
  }

  func showDirectory() {
    let path =
      status.logDir.map { URL(fileURLWithPath: $0) }
      ?? platform.script.deletingLastPathComponent().appendingPathComponent("backend/data/logs")
    if !openURL(path) { notice = "尚未创建日志目录，请先启动平台。" }
  }

  func copy(_ address: String) {
    NSPasteboard.general.clearContents()
    NSPasteboard.general.setString(address, forType: .string)
    notice = "已复制  " + address
  }
}
