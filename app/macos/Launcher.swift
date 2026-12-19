import AppKit
import SwiftUI

struct PlatformPanel: View {
  @ObservedObject var model: PanelModel
  private let accent = Color(red: 0.04, green: 0.50, blue: 0.43)
  private var lamp: Color {
    if model.busy || model.status.state == "starting" { return .orange }
    if model.status.state == "error" { return .red }
    return model.status.running ? .green : .secondary
  }
  private var bar: some View {
    HStack(spacing: 14) {
      Image(nsImage: NSApp.applicationIconImage).resizable().frame(width: 54, height: 54)
      VStack(alignment: .leading, spacing: 4) {
        Text("AI 视频生产平台").font(.system(size: 21, weight: .semibold))
        Text("本机服务控制台").foregroundStyle(.secondary)
      }
      Spacer()
      if model.busy { ProgressView().controlSize(.small) }
      HStack(spacing: 7) {
        Circle().fill(lamp).frame(width: 8, height: 8)
        Text(model.title).fontWeight(.medium)
      }.padding(.vertical, 6).padding(.horizontal, 11).background(lamp.opacity(0.12), in: Capsule())
    }
  }
  private func address(_ title: String, _ address: String?, _ fallback: String) -> some View {
    HStack(spacing: 13) {
      Text(title).foregroundStyle(.secondary).frame(width: 82, alignment: .leading)
      if let address {
        Text(address).monospacedDigit().textSelection(.enabled).lineLimit(1)
        Spacer()
        Button {
          model.copy(address)
        } label: {
          Image(systemName: "doc.on.doc").frame(width: 20)
        }.buttonStyle(.borderless).help("复制" + title).accessibilityLabel("复制" + title)
      } else {
        Text(fallback).foregroundStyle(.secondary).font(.callout)
        Spacer()
      }
    }.frame(minHeight: 23)
  }
  private var network: some View {
    VStack(alignment: .leading, spacing: 10) {
      address("本机地址", model.status.localURL?.absoluteString, "启动完成后显示")
      Divider()
      if let links = model.status.lan, !links.isEmpty {
        ForEach(links, id: \.self) { link in address("局域网地址", link, "") }
      } else {
        address(
          "局域网地址", nil,
          model.status.running
            ? (model.status.host == "0.0.0.0" ? "未找到可用的内网地址，请检查网络" : "当前仅本机可访问") : "启动完成后显示")
      }
    }.padding(15).background(.background, in: RoundedRectangle(cornerRadius: 12))
      .overlay(RoundedRectangle(cornerRadius: 12).stroke(.secondary.opacity(0.16)))
  }
  private var buttons: some View {
    HStack(spacing: 10) {
      if model.status.running {
        Button {
          Task { await model.run("status", openWhenReady: true) }
        } label: {
          Label("打开平台", systemImage: "safari").frame(minWidth: 88)
        }
        .buttonStyle(.borderedProminent).tint(accent).keyboardShortcut(.defaultAction)
      } else {
        Button {
          Task { await model.run("start") }
        } label: {
          Label("启动平台", systemImage: "play.fill").frame(minWidth: 88)
        }
        .buttonStyle(.borderedProminent).tint(accent).keyboardShortcut(.defaultAction)
      }
      Button {
        model.confirmation = "restart"
        model.confirming = true
      } label: {
        Label("重启", systemImage: "arrow.clockwise")
      }
      Button {
        model.confirmation = "stop"
        model.confirming = true
      } label: {
        Label("停止", systemImage: "stop.fill")
      }
      Spacer()
      Button {
        Task { await model.run("status") }
      } label: {
        Image(systemName: "arrow.triangle.2.circlepath")
      }
      .help("刷新服务状态").accessibilityLabel("刷新服务状态")
    }.controlSize(.large).disabled(model.busy)
  }
  private var logView: some View {
    VStack(spacing: 11) {
      HStack {
        Button {
          model.showLog.toggle()
          if model.showLog { Task { await model.refreshLog() } }
        } label: {
          Label(model.showLog ? "收起日志" : "查看日志", systemImage: "text.alignleft")
        }.buttonStyle(.borderless)
        Spacer()
        Button("打开日志目录", action: model.showDirectory).buttonStyle(.borderless)
      }
      if model.showLog {
        HStack {
          Picker("日志", selection: $model.logName) {
            Text("平台").tag("api")
            Text("Worker").tag("worker")
            Text("启动").tag("launcher")
          }.pickerStyle(.segmented).labelsHidden().frame(width: 260)
            .onChange(of: model.logName) { _ in Task { await model.refreshLog() } }
          Spacer()
          Button("刷新日志") { Task { await model.refreshLog() } }.disabled(model.logging)
        }
        ScrollViewReader { proxy in
          ScrollView {
            Text(model.logText).font(.system(size: 11, design: .monospaced))
              .textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading)
            Color.clear.frame(height: 1).id("end")
          }.padding(10).frame(height: 146)
            .background(.background, in: RoundedRectangle(cornerRadius: 8))
            .onChange(of: model.logText) { _ in proxy.scrollTo("end", anchor: .bottom) }
        }
      }
    }
  }
  var body: some View {
    VStack(alignment: .leading, spacing: 16) {
      bar
      network
      buttons
      HStack(spacing: 13) {
        Toggle("允许局域网访问", isOn: $model.lan)
        Spacer()
        Toggle("启动后打开浏览器", isOn: $model.autoOpen)
      }.toggleStyle(.switch).controlSize(.small).disabled(model.busy)
      VStack(alignment: .leading, spacing: 5) {
        if !model.notice.isEmpty || model.status.state == "error" {
          Text(model.notice.isEmpty ? model.status.message : model.notice)
            .foregroundColor(model.status.state == "error" ? .red : .secondary)
            .lineLimit(3).textSelection(.enabled)
        }
        Text(
          model.pendingChange
            ? "访问方式已修改，重启平台后生效。"
            : (model.lan ? "请仅在可信网络启用局域网访问。其他设备可使用上方地址登录。" : "当前只允许这台 Mac 访问平台。")
        )
        .foregroundColor(model.pendingChange ? .orange : .secondary)
      }.font(.callout).fixedSize(horizontal: false, vertical: true)
      Divider()
      logView
      HStack {
        Text("关闭窗口会保留后台服务")
        Spacer()
        if let pid = model.status.pid { Text("API  ·  PID \(String(pid))").monospacedDigit() }
      }.font(.caption).foregroundStyle(.secondary)
    }
    .padding(22).frame(width: 518).fixedSize(horizontal: false, vertical: true)
    .background(Color(nsColor: .windowBackgroundColor))
    .alert(model.confirmation == "restart" ? "重启平台？" : "停止平台？", isPresented: $model.confirming) {
      Button("取消", role: .cancel) {}
      Button(model.confirmation == "restart" ? "重启" : "停止", role: .destructive) {
        let action = model.confirmation
        Task { await model.run(action) }
      }
    } message: {
      Text("这会停止本项目的 API 和 Worker，可能中断正在运行的任务。请先确认队列状态。")
    }
  }
}

@MainActor final class AppDelegate: NSObject, NSApplicationDelegate {
  private(set) var window: NSWindow?
  private var timer: Timer?
  let model: PanelModel
  init(model: PanelModel) { self.model = model }

  func applicationDidFinishLaunching(_ notification: Notification) {
    let menu = NSMenu()
    let application = NSMenu()
    application.addItem(
      withTitle: "关闭窗口", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
    application.addItem(
      withTitle: "退出控制台", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
    let item = menu.addItem(withTitle: "控制台", action: nil, keyEquivalent: "")
    item.submenu = application
    let edit = NSMenu()
    edit.addItem(withTitle: "复制", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
    edit.addItem(withTitle: "全选", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
    menu.addItem(withTitle: "编辑", action: nil, keyEquivalent: "").submenu = edit
    NSApp.mainMenu = menu
    let host = NSHostingController(rootView: PlatformPanel(model: model))
    host.sizingOptions = [.preferredContentSize, .intrinsicContentSize]
    let w = NSWindow(contentViewController: host)
    w.styleMask = [.titled, .closable, .miniaturizable]
    w.title = "AI 视频生产平台"
    w.isReleasedWhenClosed = false
    w.center()
    self.window = w
    w.makeKeyAndOrderFront(nil)
    NSApp.activate(ignoringOtherApps: true)
    Task { await model.run("start") }
    timer = Timer.scheduledTimer(withTimeInterval: 8, repeats: true) { [weak self] _ in
      Task { @MainActor in
        guard let self, self.window?.occlusionState.contains(.visible) == true else { return }
        await self.model.run("status")
      }
    }
  }

  func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }
  func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool
  {
    window?.makeKeyAndOrderFront(nil)
    return true
  }
}

#if !LAUNCHER_TEST
  @main enum Launcher {
    @MainActor static func main() {
      let app = NSApplication.shared
      let delegate = AppDelegate(model: PanelModel(.installed()))
      app.setActivationPolicy(.regular)
      app.delegate = delegate
      withExtendedLifetime(delegate) { app.run() }
    }
  }
#endif
