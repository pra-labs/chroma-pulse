import Foundation
import CoreBluetooth

let targetUUID = UUID(uuidString: "D56C62C9-E407-33E3-E898-B73E52E3245E")!
let serviceUUID = CBUUID(string: "FFF0")
let charUUID = CBUUID(string: "FFF3")

let namedColors: [String: (UInt8, UInt8, UInt8)] = [
    "red": (255, 0, 0),
    "green": (0, 255, 0),
    "blue": (0, 0, 255),
    "white": (255, 255, 255),
    "warm": (255, 160, 80),
    "cyan": (0, 255, 255),
    "purple": (180, 0, 255),
    "pink": (255, 40, 140),
    "orange": (255, 100, 0),
    "yellow": (255, 220, 0),
]

func onPayload() -> [UInt8] {
    [0x7E, 0x00, 0x04, 0xF0, 0x00, 0x01, 0xFF, 0x00, 0xEF]
}

func offPayload() -> [UInt8] {
    [0x7E, 0x00, 0x04, 0x00, 0x00, 0x00, 0xFF, 0x00, 0xEF]
}

func brightnessPayload(_ val: Int) -> [UInt8] {
    let clamped = UInt8(max(0, min(100, val)))
    return [0x7E, 0x00, 0x01, clamped, 0x00, 0x00, 0x00, 0x00, 0xEF]
}

func rgbPayload(_ r: UInt8, _ g: UInt8, _ b: UInt8) -> [UInt8] {
    [0x7E, 0x00, 0x05, 0x03, r, g, b, 0x00, 0xEF]
}

func parseCommand(_ args: [String]) -> [UInt8]? {
    guard args.count >= 2 else { return nil }
    switch args[1].lowercased() {
    case "on":
        return onPayload()
    case "off":
        return offPayload()
    case "brightness", "dim":
        guard args.count >= 3, let val = Int(args[2]) else { return nil }
        return brightnessPayload(val)
    case "color", "rgb":
        guard args.count >= 3 else { return nil }
        if args.count >= 5, let r = UInt8(args[2]), let g = UInt8(args[3]), let b = UInt8(args[4]) {
            return rgbPayload(r, g, b)
        }
        let key = args[2].lowercased()
        if let (r, g, b) = namedColors[key] {
            return rgbPayload(r, g, b)
        }
        let hex = key.hasPrefix("#") ? String(key.dropFirst()) : key
        guard hex.count == 6, let val = UInt32(hex, radix: 16) else { return nil }
        let r = UInt8((val >> 16) & 0xFF)
        let g = UInt8((val >> 8) & 0xFF)
        let b = UInt8(val & 0xFF)
        return rgbPayload(r, g, b)
    default:
        return nil
    }
}

let outputLock = NSLock()
func emit(_ line: String) {
    outputLock.lock()
    print(line)
    fflush(stdout)
    outputLock.unlock()
}

// MARK: - One-shot CLI Controller

class LightController: NSObject, CBCentralManagerDelegate, CBPeripheralDelegate {
    var central: CBCentralManager!
    var target: CBPeripheral?
    let payload: [UInt8]

    init(payload: [UInt8]) {
        self.payload = payload
        super.init()
        self.central = CBCentralManager(delegate: self, queue: nil)
    }

    func centralManagerDidUpdateState(_ central: CBCentralManager) {
        if central.state == .poweredOn {
            if let p = central.retrievePeripherals(withIdentifiers: [targetUUID]).first {
                self.target = p
                p.delegate = self
                central.connect(p, options: nil)
            } else {
                central.scanForPeripherals(withServices: nil, options: nil)
            }
            DispatchQueue.main.asyncAfter(deadline: .now() + 8.0) {
                fputs("Timeout connecting to MELK-OA10.\n", stderr)
                exit(1)
            }
        } else if central.state == .unauthorized || central.state == .poweredOff {
            fputs("Bluetooth unavailable (state=\(central.state.rawValue)).\n", stderr)
            exit(1)
        }
    }

    func centralManager(_ central: CBCentralManager, didDiscover peripheral: CBPeripheral, advertisementData: [String: Any], rssi RSSI: NSNumber) {
        let name = (advertisementData[CBAdvertisementDataLocalNameKey] as? String) ?? peripheral.name ?? ""
        if name.contains("MELK") {
            central.stopScan()
            self.target = peripheral
            peripheral.delegate = self
            central.connect(peripheral, options: nil)
        }
    }

    func centralManager(_ central: CBCentralManager, didConnect peripheral: CBPeripheral) {
        peripheral.discoverServices([serviceUUID])
    }

    func centralManager(_ central: CBCentralManager, didFailToConnect peripheral: CBPeripheral, error: Error?) {
        fputs("Failed to connect: \(error?.localizedDescription ?? "unknown")\n", stderr)
        exit(1)
    }

    func peripheral(_ peripheral: CBPeripheral, didDiscoverServices error: Error?) {
        guard let svc = peripheral.services?.first(where: { $0.uuid == serviceUUID }) else {
            fputs("Service FFF0 not found.\n", stderr)
            exit(1)
        }
        peripheral.discoverCharacteristics([charUUID], for: svc)
    }

    func peripheral(_ peripheral: CBPeripheral, didDiscoverCharacteristicsFor service: CBService, error: Error?) {
        guard let ch = service.characteristics?.first(where: { $0.uuid == charUUID }) else {
            fputs("Characteristic FFF3 not found.\n", stderr)
            exit(1)
        }
        let data = Data(payload)
        let writeType: CBCharacteristicWriteType = ch.properties.contains(.writeWithoutResponse) ? .withoutResponse : .withResponse
        peripheral.writeValue(data, for: ch, type: writeType)
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.25) {
            self.central.cancelPeripheralConnection(peripheral)
            emit("OK")
            exit(0)
        }
    }
}

// MARK: - Daemon Controller

class DaemonController: NSObject, CBCentralManagerDelegate, CBPeripheralDelegate {
    private let bleQueue = DispatchQueue(label: "melk.ble")
    private let stdinQueue = DispatchQueue(label: "melk.stdin")

    private var central: CBCentralManager!
    private var target: CBPeripheral?
    private var writeChar: CBCharacteristic?

    private var backoffSeconds: Double = 1.0
    private let maxBackoffSeconds: Double = 10.0
    private var reconnectScheduled = false
    private var reconnectWorkItem: DispatchWorkItem?
    private var scanTimer: DispatchSourceTimer?
    private var isShuttingDown = false

    private var currentRGB: (UInt8, UInt8, UInt8) = (255, 255, 255)
    private var fadeTimer: DispatchSourceTimer?

    override init() {
        super.init()
        self.central = CBCentralManager(delegate: self, queue: bleQueue)
    }

    func start() {
        stdinQueue.async { [weak self] in
            while let rawLine = readLine(strippingNewline: true) {
                let line = rawLine.trimmingCharacters(in: .whitespacesAndNewlines)
                if line.isEmpty { continue }

                if line.uppercased() == "QUIT" {
                    self?.shutdown()
                    return
                }

                self?.bleQueue.async {
                    self?.handleCommand(line)
                }
            }
            // stdin EOF
            self?.shutdown()
        }
    }

    private func shutdown() {
        bleQueue.async { [weak self] in
            guard let self = self else { return }
            self.isShuttingDown = true
            self.cancelAllTimers()
            if self.central.state == .poweredOn, self.central.isScanning {
                self.central.stopScan()
            }
            if let p = self.target {
                self.central.cancelPeripheralConnection(p)
            }
            exit(0)
        }
    }

    private func connectOrScan() {
        guard !isShuttingDown, central.state == .poweredOn else { return }
        cancelReconnectTimer()
        cancelScanTimer()
        emit("STATE:scanning")
        if let p = central.retrievePeripherals(withIdentifiers: [targetUUID]).first {
            self.target = p
            p.delegate = self
            central.connect(p, options: nil)
        } else {
            startScanWithTimeout()
        }
    }

    private func startScanWithTimeout() {
        guard !isShuttingDown, central.state == .poweredOn else { return }
        cancelScanTimer()
        central.scanForPeripherals(withServices: nil, options: nil)
        let timer = DispatchSource.makeTimerSource(queue: bleQueue)
        timer.schedule(deadline: .now() + 8.0)
        timer.setEventHandler { [weak self] in
            guard let self = self, !self.isShuttingDown else { return }
            self.cancelScanTimer()
            if self.central.state == .poweredOn, self.central.isScanning {
                self.central.stopScan()
            }
            emit("STATE:disconnected")
            self.scheduleReconnect()
        }
        self.scanTimer = timer
        timer.resume()
    }

    private func scheduleReconnect() {
        guard !isShuttingDown, !reconnectScheduled, central.state == .poweredOn else { return }
        reconnectScheduled = true
        let delay = backoffSeconds
        backoffSeconds = min(maxBackoffSeconds, backoffSeconds * 2.0)
        let work = DispatchWorkItem { [weak self] in
            guard let self = self, !self.isShuttingDown else { return }
            self.reconnectScheduled = false
            self.reconnectWorkItem = nil
            self.connectOrScan()
        }
        reconnectWorkItem = work
        bleQueue.asyncAfter(deadline: .now() + delay, execute: work)
    }

    private func cancelFade() {
        fadeTimer?.cancel()
        fadeTimer = nil
    }

    private func cancelScanTimer() {
        scanTimer?.cancel()
        scanTimer = nil
    }

    private func cancelReconnectTimer() {
        reconnectWorkItem?.cancel()
        reconnectWorkItem = nil
        reconnectScheduled = false
    }

    private func cancelAllTimers() {
        cancelFade()
        cancelScanTimer()
        cancelReconnectTimer()
    }

    private func writeBytes(_ bytes: [UInt8]) -> Bool {
        guard let p = target, let ch = writeChar, p.state == .connected else {
            return false
        }
        let writeType: CBCharacteristicWriteType = ch.properties.contains(.writeWithoutResponse) ? .withoutResponse : .withResponse
        p.writeValue(Data(bytes), for: ch, type: writeType)
        return true
    }

    private func handleCommand(_ line: String) {
        let parts = line.split(whereSeparator: { $0.isWhitespace }).map(String.init)
        guard let cmd = parts.first?.uppercased() else {
            emit("ERR empty command")
            return
        }

        switch cmd {
        case "ON":
            cancelFade()
            if writeBytes(onPayload()) {
                emit("OK")
            } else {
                emit("ERR not connected")
            }

        case "OFF":
            cancelFade()
            if writeBytes(offPayload()) {
                emit("OK")
            } else {
                emit("ERR not connected")
            }

        case "BRIGHTNESS":
            guard parts.count == 2, let val = Int(parts[1]) else {
                emit("ERR usage: BRIGHTNESS <0-100>")
                return
            }
            if writeBytes(brightnessPayload(val)) {
                emit("OK")
            } else {
                emit("ERR not connected")
            }

        case "RGB":
            guard parts.count == 4,
                  let r = UInt8(parts[1]),
                  let g = UInt8(parts[2]),
                  let b = UInt8(parts[3]) else {
                emit("ERR usage: RGB <r> <g> <b>")
                return
            }
            cancelFade()
            if writeBytes(rgbPayload(r, g, b)) {
                currentRGB = (r, g, b)
                emit("OK")
            } else {
                emit("ERR not connected")
            }

        case "FADE":
            guard parts.count == 5,
                  let r = UInt8(parts[1]),
                  let g = UInt8(parts[2]),
                  let b = UInt8(parts[3]),
                  let durationMs = Int(parts[4]),
                  durationMs >= 0 else {
                emit("ERR usage: FADE <r> <g> <b> <duration_ms>")
                return
            }
            cancelFade()
            guard target?.state == .connected, writeChar != nil else {
                emit("ERR not connected")
                return
            }

            let stepMs = 40
            if durationMs < stepMs {
                _ = writeBytes(rgbPayload(r, g, b))
                currentRGB = (r, g, b)
                emit("OK")
                return
            }

            let totalSteps = max(1, durationMs / stepMs)
            let startRGB = currentRGB
            let targetRGB = (r, g, b)
            var step = 0

            let timer = DispatchSource.makeTimerSource(queue: bleQueue)
            timer.schedule(deadline: .now() + .milliseconds(stepMs), repeating: .milliseconds(stepMs), leeway: .milliseconds(5))
            timer.setEventHandler { [weak self] in
                guard let self = self else { return }
                step += 1
                let t = min(1.0, Double(step) / Double(totalSteps))
                let nr = UInt8(max(0, min(255, Int((Double(startRGB.0) + (Double(targetRGB.0) - Double(startRGB.0)) * t).rounded()))))
                let ng = UInt8(max(0, min(255, Int((Double(startRGB.1) + (Double(targetRGB.1) - Double(startRGB.1)) * t).rounded()))))
                let nb = UInt8(max(0, min(255, Int((Double(startRGB.2) + (Double(targetRGB.2) - Double(startRGB.2)) * t).rounded()))))

                if self.writeBytes(rgbPayload(nr, ng, nb)) {
                    self.currentRGB = (nr, ng, nb)
                } else {
                    self.cancelFade()
                    return
                }

                if step >= totalSteps {
                    self.cancelFade()
                }
            }
            self.fadeTimer = timer
            timer.resume()
            emit("OK")

        case "RECONNECT":
            cancelReconnectTimer()
            cancelScanTimer()
            if central.state == .poweredOn, central.isScanning {
                central.stopScan()
            }
            backoffSeconds = 1.0
            connectOrScan()
            emit("OK")

        default:
            emit("ERR unknown command: \(cmd)")
        }
    }

    // MARK: CBCentralManagerDelegate

    func centralManagerDidUpdateState(_ central: CBCentralManager) {
        switch central.state {
        case .poweredOn:
            cancelAllTimers()
            backoffSeconds = 1.0
            connectOrScan()
        case .poweredOff:
            cancelAllTimers()
            writeChar = nil
            emit("STATE:bt_off")
        case .unauthorized:
            cancelAllTimers()
            writeChar = nil
            emit("STATE:bt_unauthorized")
        case .unsupported:
            cancelAllTimers()
            writeChar = nil
            emit("STATE:bt_off")
        default:
            break
        }
    }

    func centralManager(_ central: CBCentralManager, didDiscover peripheral: CBPeripheral, advertisementData: [String: Any], rssi RSSI: NSNumber) {
        let name = (advertisementData[CBAdvertisementDataLocalNameKey] as? String) ?? peripheral.name ?? ""
        if name.contains("MELK") {
            cancelScanTimer()
            central.stopScan()
            self.target = peripheral
            peripheral.delegate = self
            central.connect(peripheral, options: nil)
        }
    }

    func centralManager(_ central: CBCentralManager, didConnect peripheral: CBPeripheral) {
        peripheral.discoverServices([serviceUUID])
    }

    func centralManager(_ central: CBCentralManager, didFailToConnect peripheral: CBPeripheral, error: Error?) {
        cancelFade()
        writeChar = nil
        emit("STATE:disconnected")
        scheduleReconnect()
    }

    func centralManager(_ central: CBCentralManager, didDisconnectPeripheral peripheral: CBPeripheral, error: Error?) {
        cancelFade()
        writeChar = nil
        emit("STATE:disconnected")
        scheduleReconnect()
    }

    // MARK: CBPeripheralDelegate

    func peripheral(_ peripheral: CBPeripheral, didDiscoverServices error: Error?) {
        guard error == nil, let svc = peripheral.services?.first(where: { $0.uuid == serviceUUID }) else {
            central.cancelPeripheralConnection(peripheral)
            return
        }
        peripheral.discoverCharacteristics([charUUID], for: svc)
    }

    func peripheral(_ peripheral: CBPeripheral, didDiscoverCharacteristicsFor service: CBService, error: Error?) {
        guard error == nil, let ch = service.characteristics?.first(where: { $0.uuid == charUUID }) else {
            central.cancelPeripheralConnection(peripheral)
            return
        }
        self.writeChar = ch
        self.backoffSeconds = 1.0
        emit("STATE:connected")
    }
}

// MARK: - Entry Point

if CommandLine.arguments.contains("--daemon") {
    let daemon = DaemonController()
    daemon.start()
    RunLoop.main.run()
} else {
    guard let payload = parseCommand(CommandLine.arguments) else {
        fputs("""
        Usage:
          melk on
          melk off
          melk color <hex|name|r g b>   (names: \(namedColors.keys.sorted().joined(separator: ", ")))
          melk brightness <0-100>
          melk --daemon

        """, stderr)
        exit(2)
    }

    let controller = LightController(payload: payload)
    _ = controller
    RunLoop.main.run()
}
