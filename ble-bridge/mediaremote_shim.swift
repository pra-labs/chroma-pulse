import Foundation

private typealias GetNowPlayingInfoFn = @convention(c) (DispatchQueue, @escaping ([String: Any]) -> Void) -> Void
private typealias GetIsPlayingFn = @convention(c) (DispatchQueue, @escaping (Bool) -> Void) -> Void
private typealias GetClientFn = @convention(c) (DispatchQueue, @escaping (AnyObject?) -> Void) -> Void

private struct ShimOutput: Codable {
    let app_name: String?
    let player_state: String
    let title: String?
    let artist: String?
    let album: String?
    let duration_ms: Int
    let position_ms: Int
    let updated_at: Int64
    let artwork_data: String?
    let artwork_url: String?
}

@_cdecl("mr_print_now_playing")
public func mr_print_now_playing() {
    let path = "/System/Library/PrivateFrameworks/MediaRemote.framework/MediaRemote"
    guard let h = dlopen(path, RTLD_LAZY),
          let infoSym = dlsym(h, "MRMediaRemoteGetNowPlayingInfo") else {
        return
    }

    let getInfo = unsafeBitCast(infoSym, to: GetNowPlayingInfoFn.self)
    let getIsPlaying = dlsym(h, "MRMediaRemoteGetNowPlayingApplicationIsPlaying").map { unsafeBitCast($0, to: GetIsPlayingFn.self) }
    let getClient = dlsym(h, "MRMediaRemoteGetNowPlayingClient").map { unsafeBitCast($0, to: GetClientFn.self) }

    let group = DispatchGroup()
    var infoDict: [String: Any] = [:]
    var isPlayingFlag: Bool? = nil
    var clientName: String? = nil

    group.enter()
    getInfo(DispatchQueue.global(qos: .userInitiated)) { dict in
        infoDict = dict
        group.leave()
    }

    if let getPlaying = getIsPlaying {
        group.enter()
        getPlaying(DispatchQueue.global(qos: .userInitiated)) { playing in
            isPlayingFlag = playing
            group.leave()
        }
    }

    if let getCli = getClient {
        group.enter()
        getCli(DispatchQueue.global(qos: .userInitiated)) { client in
            if let obj = client as? NSObject {
                if obj.responds(to: Selector(("displayName"))),
                   let name = obj.value(forKey: "displayName") as? String,
                   !name.isEmpty {
                    clientName = name
                } else if obj.responds(to: Selector(("bundleIdentifier"))),
                          let bid = obj.value(forKey: "bundleIdentifier") as? String,
                          !bid.isEmpty {
                    clientName = bid.components(separatedBy: ".").last
                }
            }
            group.leave()
        }
    }

    _ = group.wait(timeout: .now() + 1.2)

    guard let title = infoDict["kMRMediaRemoteNowPlayingInfoTitle"] as? String,
          !title.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
        return
    }

    let artist = (infoDict["kMRMediaRemoteNowPlayingInfoArtist"] as? String)?
        .trimmingCharacters(in: .whitespacesAndNewlines)
    let album = (infoDict["kMRMediaRemoteNowPlayingInfoAlbum"] as? String)?
        .trimmingCharacters(in: .whitespacesAndNewlines)
    let durationSec = (infoDict["kMRMediaRemoteNowPlayingInfoDuration"] as? NSNumber)?.doubleValue ?? 0.0
    let playbackRate = (infoDict["kMRMediaRemoteNowPlayingInfoPlaybackRate"] as? NSNumber)?.doubleValue ?? 0.0

    var elapsedSec = (infoDict["kMRMediaRemoteNowPlayingInfoElapsedTime"] as? NSNumber)?.doubleValue ?? 0.0
    if playbackRate > 0, let ts = infoDict["kMRMediaRemoteNowPlayingInfoTimestamp"] as? Date {
        elapsedSec += max(0.0, Date().timeIntervalSince(ts)) * playbackRate
    }
    if durationSec > 0 {
        elapsedSec = min(durationSec, max(0.0, elapsedSec))
    } else {
        elapsedSec = max(0.0, elapsedSec)
    }

    let playing = isPlayingFlag ?? (playbackRate > 0)
    let playerState = playing ? "playing" : "paused"

    var artworkBase64: String? = nil
    if let artData = infoDict["kMRMediaRemoteNowPlayingInfoArtworkData"] as? Data, !artData.isEmpty {
        artworkBase64 = artData.base64EncodedString()
    }

    let out = ShimOutput(
        app_name: clientName,
        player_state: playerState,
        title: title,
        artist: artist?.isEmpty == true ? nil : artist,
        album: album?.isEmpty == true ? nil : album,
        duration_ms: max(0, Int((durationSec * 1000.0).rounded())),
        position_ms: max(0, Int((elapsedSec * 1000.0).rounded())),
        updated_at: Int64(Date().timeIntervalSince1970 * 1000.0),
        artwork_data: artworkBase64,
        artwork_url: nil
    )

    let encoder = JSONEncoder()
    encoder.outputFormatting = [.withoutEscapingSlashes]
    if let data = try? encoder.encode(out), let json = String(data: data, encoding: .utf8) {
        print(json)
    }
}
