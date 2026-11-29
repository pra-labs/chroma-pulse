import Foundation
import ScreenCaptureKit
import CoreMedia
import CoreVideo
import Accelerate
import CoreGraphics

// MARK: - Helpers

func emitJSON(_ dict: [String: Any]) {
    guard let data = try? JSONSerialization.data(withJSONObject: dict, options: []),
          let str = String(data: data, encoding: .utf8) else { return }
    print(str)
    fflush(stdout)
}

func emitPermissionNeeded(_ detail: String = "Grant Screen & System Audio Recording in System Settings > Privacy & Security") {
    emitJSON([
        "type": "status",
        "state": "permission_needed",
        "detail": detail
    ])
}

func rgbToHSV(_ r: Float, _ g: Float, _ b: Float) -> (h: Float, s: Float, v: Float) {
    let maxC = max(r, max(g, b))
    let minC = min(r, min(g, b))
    let delta = maxC - minC

    var h: Float = 0
    if delta > 0.0001 {
        if maxC == r {
            h = ((g - b) / delta).truncatingRemainder(dividingBy: 6)
        } else if maxC == g {
            h = (b - r) / delta + 2
        } else {
            h = (r - g) / delta + 4
        }
        h /= 6
        if h < 0 { h += 1 }
    }
    let s: Float = maxC > 0.0001 ? delta / maxC : 0
    return (h, s, maxC)
}

func hsvToRGB(_ h: Float, _ s: Float, _ v: Float) -> (UInt8, UInt8, UInt8) {
    let i = Int(floor(h * 6))
    let f = h * 6 - Float(i)
    let p = v * (1 - s)
    let q = v * (1 - f * s)
    let t = v * (1 - (1 - f) * s)

    let (r, g, b): (Float, Float, Float)
    switch i % 6 {
    case 0: (r, g, b) = (v, t, p)
    case 1: (r, g, b) = (q, v, p)
    case 2: (r, g, b) = (p, v, t)
    case 3: (r, g, b) = (p, q, v)
    case 4: (r, g, b) = (t, p, v)
    default: (r, g, b) = (v, p, q)
    }
    return (
        UInt8(max(0, min(255, Int(r * 255)))),
        UInt8(max(0, min(255, Int(g * 255)))),
        UInt8(max(0, min(255, Int(b * 255))))
    )
}

func boostSaturation(_ r: UInt8, _ g: UInt8, _ b: UInt8, factor: Float = 1.25) -> (UInt8, UInt8, UInt8) {
    let rf = Float(r) / 255.0
    let gf = Float(g) / 255.0
    let bf = Float(b) / 255.0
    let (h, s, v) = rgbToHSV(rf, gf, bf)
    let boostedS = min(1.0, s * factor)
    return hsvToRGB(h, boostedS, v)
}

func toHex(_ r: UInt8, _ g: UInt8, _ b: UInt8) -> String {
    return String(format: "#%02X%02X%02X", r, g, b)
}

// MARK: - CLI Args

enum CaptureMode: String {
    case video, audio, both
}

enum SourceType: String {
    case display, window
}

struct Config {
    var listSources = false
    var mode: CaptureMode = .both
    var sourceType: SourceType = .display
    var sourceID: UInt32?
}

func parseArgs() -> Config {
    var cfg = Config()
    let args = CommandLine.arguments
    var i = 1
    while i < args.count {
        switch args[i] {
        case "--list-sources":
            cfg.listSources = true
        case "--mode":
            if i + 1 < args.count, let m = CaptureMode(rawValue: args[i + 1]) {
                cfg.mode = m
                i += 1
            }
        case "--source-type":
            if i + 1 < args.count, let st = SourceType(rawValue: args[i + 1]) {
                cfg.sourceType = st
                i += 1
            }
        case "--source-id":
            if i + 1 < args.count, let sid = UInt32(args[i + 1]) {
                cfg.sourceID = sid
                i += 1
            }
        default:
            break
        }
        i += 1
    }
    return cfg
}

// MARK: - Stream Delegate & Output

final class SamplerDelegate: NSObject, SCStreamDelegate, SCStreamOutput {
    private let mode: CaptureMode
    private var lastAudioEmitTime: UInt64 = 0
    private let audioThrottleNs: UInt64 = 55_000_000 // ~18 Hz

    init(mode: CaptureMode) {
        self.mode = mode
    }

    func stream(_ stream: SCStream, didStopWithError error: Error) {
        let nsErr = error as NSError
        if nsErr.domain == SCStreamErrorDomain || nsErr.code == -3801 || nsErr.code == -3802 {
            emitPermissionNeeded()
        } else {
            emitJSON([
                "type": "status",
                "state": "error",
                "detail": nsErr.localizedDescription
            ])
        }
        exit(1)
    }

    func stream(_ stream: SCStream, didOutputSampleBuffer sampleBuffer: CMSampleBuffer, of type: SCStreamOutputType) {
        guard CMSampleBufferIsValid(sampleBuffer) else { return }
        if type == .screen {
            if mode == .video || mode == .both {
                processVideo(sampleBuffer)
            }
        } else if type == .audio {
            if mode == .audio || mode == .both {
                processAudio(sampleBuffer)
            }
        }
    }

    private func processVideo(_ sampleBuffer: CMSampleBuffer) {
        guard let pixelBuffer = CMSampleBufferGetImageBuffer(sampleBuffer) else { return }
        CVPixelBufferLockBaseAddress(pixelBuffer, .readOnly)
        defer { CVPixelBufferUnlockBaseAddress(pixelBuffer, .readOnly) }

        guard let baseAddr = CVPixelBufferGetBaseAddress(pixelBuffer) else { return }
        let width = CVPixelBufferGetWidth(pixelBuffer)
        let height = CVPixelBufferGetHeight(pixelBuffer)
        let bytesPerRow = CVPixelBufferGetBytesPerRow(pixelBuffer)
        let ptr = baseAddr.assumingMemoryBound(to: UInt8.self)

        struct Bucket {
            var weight: Float = 0
            var rSum: Float = 0
            var gSum: Float = 0
            var bSum: Float = 0
            var count: Float = 0
        }

        var buckets: [Int: Bucket] = [:]
        var fallbackR: Float = 0
        var fallbackG: Float = 0
        var fallbackB: Float = 0
        var totalPixels: Float = 0

        for y in 0..<height {
            let row = ptr.advanced(by: y * bytesPerRow)
            for x in 0..<width {
                let offset = x * 4
                let b = row[offset]
                let g = row[offset + 1]
                let r = row[offset + 2]

                fallbackR += Float(r)
                fallbackG += Float(g)
                fallbackB += Float(b)
                totalPixels += 1

                let maxC = max(r, max(g, b))
                let minC = min(r, min(g, b))
                if maxC < 20 || (maxC - minC) < 15 {
                    continue
                }

                let sat = Float(maxC - minC) / Float(maxC)
                let key = (Int(r >> 4) << 8) | (Int(g >> 4) << 4) | Int(b >> 4)
                var bucket = buckets[key] ?? Bucket()
                let w = 0.5 + sat * 2.0
                bucket.weight += w
                bucket.rSum += Float(r)
                bucket.gSum += Float(g)
                bucket.bSum += Float(b)
                bucket.count += 1
                buckets[key] = bucket
            }
        }

        let primary: (UInt8, UInt8, UInt8)
        let secondary: (UInt8, UInt8, UInt8)

        if buckets.isEmpty {
            let denom = max(1, totalPixels)
            let avgR = UInt8(fallbackR / denom)
            let avgG = UInt8(fallbackG / denom)
            let avgB = UInt8(fallbackB / denom)
            primary = (avgR, avgG, avgB)
            secondary = primary
        } else {
            let sorted = buckets.values.sorted { $0.weight > $1.weight }
            let top1 = sorted[0]
            let pRaw = (
                UInt8(top1.rSum / top1.count),
                UInt8(top1.gSum / top1.count),
                UInt8(top1.bSum / top1.count)
            )
            primary = boostSaturation(pRaw.0, pRaw.1, pRaw.2)

            if sorted.count > 1 {
                let top2 = sorted[1]
                let sRaw = (
                    UInt8(top2.rSum / top2.count),
                    UInt8(top2.gSum / top2.count),
                    UInt8(top2.bSum / top2.count)
                )
                secondary = boostSaturation(sRaw.0, sRaw.1, sRaw.2)
            } else {
                secondary = primary
            }
        }

        emitJSON([
            "type": "frame",
            "primary_hex": toHex(primary.0, primary.1, primary.2),
            "secondary_hex": toHex(secondary.0, secondary.1, secondary.2),
            "rgb": [Int(primary.0), Int(primary.1), Int(primary.2)]
        ])
    }

    private func processAudio(_ sampleBuffer: CMSampleBuffer) {
        let now = DispatchTime.now().uptimeNanoseconds
        if now - lastAudioEmitTime < audioThrottleNs {
            return
        }

        var blockBuffer: CMBlockBuffer?
        var audioBufferList = AudioBufferList(
            mNumberBuffers: 1,
            mBuffers: AudioBuffer(mNumberChannels: 1, mDataByteSize: 0, mData: nil)
        )

        let status = CMSampleBufferGetAudioBufferListWithRetainedBlockBuffer(
            sampleBuffer,
            bufferListSizeNeededOut: nil,
            bufferListOut: &audioBufferList,
            bufferListSize: MemoryLayout<AudioBufferList>.size,
            blockBufferAllocator: nil,
            blockBufferMemoryAllocator: nil,
            flags: 0,
            blockBufferOut: &blockBuffer
        )

        guard status == noErr,
              let mData = audioBufferList.mBuffers.mData else { return }

        let sampleCount = Int(audioBufferList.mBuffers.mDataByteSize) / MemoryLayout<Float>.size
        guard sampleCount > 0 else { return }

        let samples = mData.assumingMemoryBound(to: Float.self)
        var rms: Float = 0
        vDSP_rmsqv(samples, 1, &rms, vDSP_Length(sampleCount))

        let energy = Double(min(1.0, max(0.0, rms * 4.0)))
        lastAudioEmitTime = now
        emitJSON([
            "type": "audio",
            "energy": (energy * 1000).rounded() / 1000
        ])
    }
}

// MARK: - Main

@main
struct SCKSampler {
    static var activeStream: SCStream?

    static func main() async {
        let cfg = parseArgs()

        signal(SIGINT, SIG_IGN)
        signal(SIGTERM, SIG_IGN)

        let shutdownHandler: () -> Void = {
            Task {
                if let stream = activeStream {
                    try? await stream.stopCapture()
                }
                exit(0)
            }
        }

        let sigintSource = DispatchSource.makeSignalSource(signal: SIGINT, queue: .main)
        sigintSource.setEventHandler(handler: shutdownHandler)
        sigintSource.resume()

        let sigtermSource = DispatchSource.makeSignalSource(signal: SIGTERM, queue: .main)
        sigtermSource.setEventHandler(handler: shutdownHandler)
        sigtermSource.resume()

        do {
            let content = try await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: true)

            if cfg.listSources {
                let mainID = CGMainDisplayID()
                let displays: [[String: Any]] = content.displays.map { d in
                    [
                        "id": d.displayID,
                        "width": d.width,
                        "height": d.height,
                        "is_main": d.displayID == mainID
                    ]
                }
                let windows: [[String: Any]] = content.windows.compactMap { w in
                    let title = w.title ?? ""
                    let appName = w.owningApplication?.applicationName ?? ""
                    if title.isEmpty && appName.isEmpty { return nil }
                    return [
                        "id": w.windowID,
                        "title": title,
                        "app_name": appName
                    ]
                }
                emitJSON([
                    "displays": displays,
                    "windows": windows
                ])
                exit(0)
            }

            let filter: SCContentFilter
            if cfg.sourceType == .window, let sid = cfg.sourceID,
               let win = content.windows.first(where: { $0.windowID == sid }) {
                filter = SCContentFilter(desktopIndependentWindow: win)
            } else {
                let targetID = cfg.sourceID ?? CGMainDisplayID()
                let display = content.displays.first(where: { $0.displayID == targetID }) ?? content.displays.first
                guard let selectedDisplay = display else {
                    emitJSON(["type": "status", "state": "error", "detail": "No display available"])
                    exit(1)
                }
                filter = SCContentFilter(display: selectedDisplay, excludingWindows: [])
            }

            let streamConfig = SCStreamConfiguration()
            streamConfig.showsCursor = false

            if cfg.mode == .video || cfg.mode == .both {
                streamConfig.width = 64
                streamConfig.height = 36
                streamConfig.pixelFormat = kCVPixelFormatType_32BGRA
                streamConfig.minimumFrameInterval = CMTime(value: 1, timescale: 10)
                streamConfig.queueDepth = 3
            } else {
                streamConfig.width = 2
                streamConfig.height = 2
                streamConfig.minimumFrameInterval = CMTime(value: 10, timescale: 1)
                streamConfig.queueDepth = 1
            }

            if cfg.mode == .audio || cfg.mode == .both {
                streamConfig.capturesAudio = true
                streamConfig.excludesCurrentProcessAudio = true
                streamConfig.sampleRate = 48000
                streamConfig.channelCount = 1
            }

            let delegate = SamplerDelegate(mode: cfg.mode)
            let stream = SCStream(filter: filter, configuration: streamConfig, delegate: delegate)
            let queue = DispatchQueue(label: "com.pralabs.chromapulse.sck", qos: .userInteractive)

            if cfg.mode == .video || cfg.mode == .both {
                try stream.addStreamOutput(delegate, type: .screen, sampleHandlerQueue: queue)
            }
            if cfg.mode == .audio || cfg.mode == .both {
                try stream.addStreamOutput(delegate, type: .audio, sampleHandlerQueue: queue)
            }

            activeStream = stream
            try await stream.startCapture()
            emitJSON(["type": "status", "state": "running", "detail": "ScreenCaptureKit active"])

            while true {
                try await Task.sleep(nanoseconds: 1_000_000_000)
            }
        } catch {
            let nsErr = error as NSError
            if nsErr.domain == SCStreamErrorDomain || nsErr.code == -3801 || nsErr.code == -3802 {
                emitPermissionNeeded()
            } else {
                emitJSON([
                    "type": "status",
                    "state": "error",
                    "detail": nsErr.localizedDescription
                ])
            }
            exit(1)
        }
    }
}
