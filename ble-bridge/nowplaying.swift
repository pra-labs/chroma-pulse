import Foundation
import AppKit

// MARK: - Data Model

struct NowPlayingOutput: Encodable {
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

// MARK: - MediaRemote Dynamic Bridge

final class MediaRemoteBridge {
    private let handle: UnsafeMutableRawPointer?

    typealias GetNowPlayingInfoFn = @convention(c) (DispatchQueue, @escaping ([String: Any]) -> Void) -> Void
    typealias GetIsPlayingFn = @convention(c) (DispatchQueue, @escaping (Bool) -> Void) -> Void
    typealias GetClientFn = @convention(c) (DispatchQueue, @escaping (AnyObject?) -> Void) -> Void
    typealias SendCommandFn = @convention(c) (UInt32, AnyObject?) -> Bool
    typealias SetElapsedTimeFn = @convention(c) (Double) -> Void

    private let getInfoFn: GetNowPlayingInfoFn?
    private let getIsPlayingFn: GetIsPlayingFn?
    private let getClientFn: GetClientFn?
    private let sendCommandFn: SendCommandFn?
    private let setElapsedTimeFn: SetElapsedTimeFn?

    init() {
        let path = "/System/Library/PrivateFrameworks/MediaRemote.framework/MediaRemote"
        self.handle = dlopen(path, RTLD_NOW)
        if let h = handle {
            self.getInfoFn = dlsym(h, "MRMediaRemoteGetNowPlayingInfo").map { unsafeBitCast($0, to: GetNowPlayingInfoFn.self) }
            self.getIsPlayingFn = dlsym(h, "MRMediaRemoteGetNowPlayingApplicationIsPlaying").map { unsafeBitCast($0, to: GetIsPlayingFn.self) }
            self.getClientFn = dlsym(h, "MRMediaRemoteGetNowPlayingClient").map { unsafeBitCast($0, to: GetClientFn.self) }
            self.sendCommandFn = dlsym(h, "MRMediaRemoteSendCommand").map { unsafeBitCast($0, to: SendCommandFn.self) }
            self.setElapsedTimeFn = dlsym(h, "MRMediaRemoteSetElapsedTime").map { unsafeBitCast($0, to: SetElapsedTimeFn.self) }
        } else {
            self.getInfoFn = nil
            self.getIsPlayingFn = nil
            self.getClientFn = nil
            self.sendCommandFn = nil
            self.setElapsedTimeFn = nil
        }
    }

    func fetchNowPlaying() -> NowPlayingOutput? {
        guard let getInfo = getInfoFn else { return nil }

        let group = DispatchGroup()
        var infoDict: [String: Any] = [:]
        var isPlayingFlag: Bool? = nil
        var clientName: String? = nil

        group.enter()
        getInfo(DispatchQueue.global(qos: .userInitiated)) { dict in
            infoDict = dict
            group.leave()
        }

        if let getPlaying = getIsPlayingFn {
            group.enter()
            getPlaying(DispatchQueue.global(qos: .userInitiated)) { playing in
                isPlayingFlag = playing
                group.leave()
            }
        }

        if let getClient = getClientFn {
            group.enter()
            getClient(DispatchQueue.global(qos: .userInitiated)) { client in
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
            return nil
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

        let nowMs = Int64(Date().timeIntervalSince1970 * 1000.0)
        return NowPlayingOutput(
            app_name: clientName,
            player_state: playerState,
            title: title,
            artist: artist?.isEmpty == true ? nil : artist,
            album: album?.isEmpty == true ? nil : album,
            duration_ms: max(0, Int((durationSec * 1000.0).rounded())),
            position_ms: max(0, Int((elapsedSec * 1000.0).rounded())),
            updated_at: nowMs,
            artwork_data: artworkBase64,
            artwork_url: nil
        )
    }

    func sendCommand(_ command: String, seekSeconds: Double? = nil) -> Bool {
        if command == "seek", let secs = seekSeconds, let setElapsed = setElapsedTimeFn {
            setElapsed(max(0.0, secs))
            return true
        }
        guard let sendCmd = sendCommandFn else { return false }
        let code: UInt32
        switch command {
        case "playpause": code = 2 // kMRTogglePlayPause
        case "next": code = 4      // kMRNextTrack
        case "previous": code = 5  // kMRPreviousTrack
        default: return false
        }
        return sendCmd(code, nil)
    }
}

// MARK: - AppleScript Fallback (Spotify & Apple Music)

let fieldSep = "||CHROMA||"

func runAppleScript(_ source: String) -> String? {
    var error: NSDictionary?
    guard let script = NSAppleScript(source: source) else { return nil }
    let result = script.executeAndReturnError(&error)
    if error != nil { return nil }
    return result.stringValue
}

func cleanField(_ s: String?) -> String? {
    guard let s = s?.trimmingCharacters(in: .whitespacesAndNewlines),
          !s.isEmpty, s != "missing value" else {
        return nil
    }
    return s
}

func parseDoubleMs(_ s: String?, scale: Double) -> Int {
    guard let cleaned = cleanField(s)?.replacingOccurrences(of: ",", with: "."),
          let val = Double(cleaned), val > 0 else {
        return 0
    }
    return Int((val * scale).rounded())
}

func querySpotifyAppleScript() -> NowPlayingOutput? {
    let source = """
    tell application "System Events"
        set isRunning to (name of processes) contains "Spotify"
    end tell
    if not isRunning then return "not_running"
    tell application "Spotify"
        set pState to player state as string
        if pState is "stopped" then return "stopped"
        set tName to (name of current track as string)
        set tArtist to (artist of current track as string)
        set tAlbum to (album of current track as string)
        set tArt to ""
        try
            set tArt to (artwork url of current track as string)
        end try
        set tDur to (duration of current track as string)
        set pPos to (player position as string)
        return pState & "\(fieldSep)" & tName & "\(fieldSep)" & tArtist & "\(fieldSep)" & tAlbum & "\(fieldSep)" & tArt & "\(fieldSep)" & tDur & "\(fieldSep)" & pPos
    end tell
    """
    guard let raw = runAppleScript(source), raw != "not_running", raw != "stopped" else {
        return nil
    }
    let parts = raw.components(separatedBy: fieldSep)
    guard parts.count >= 7 else { return nil }
    let state = cleanField(parts[0]) ?? "stopped"
    let title = cleanField(parts[1])
    guard let title else { return nil }

    let nowMs = Int64(Date().timeIntervalSince1970 * 1000.0)
    return NowPlayingOutput(
        app_name: "Spotify",
        player_state: state == "playing" ? "playing" : "paused",
        title: title,
        artist: cleanField(parts[2]),
        album: cleanField(parts[3]),
        duration_ms: parseDoubleMs(parts[5], scale: 1.0),
        position_ms: parseDoubleMs(parts[6], scale: 1000.0),
        updated_at: nowMs,
        artwork_data: nil,
        artwork_url: cleanField(parts[4])
    )
}

func fetchMusicArtworkBase64() -> String? {
    let source = """
    tell application "Music"
        if (count of artworks of current track) > 0 then
            return raw data of artwork 1 of current track
        end if
    end tell
    """
    var error: NSDictionary?
    guard let script = NSAppleScript(source: source) else { return nil }
    let desc = script.executeAndReturnError(&error)
    guard error == nil, desc.data.count > 0 else { return nil }
    return desc.data.base64EncodedString()
}

func queryMusicAppleScript() -> NowPlayingOutput? {
    let source = """
    tell application "System Events"
        set isRunning to (name of processes) contains "Music"
    end tell
    if not isRunning then return "not_running"
    tell application "Music"
        set pState to player state as string
        if pState is "stopped" then return "stopped"
        set tName to (name of current track as string)
        set tArtist to (artist of current track as string)
        set tAlbum to (album of current track as string)
        set tDur to (duration of current track as string)
        set pPos to (player position as string)
        return pState & "\(fieldSep)" & tName & "\(fieldSep)" & tArtist & "\(fieldSep)" & tAlbum & "\(fieldSep)" & tDur & "\(fieldSep)" & pPos
    end tell
    """
    guard let raw = runAppleScript(source), raw != "not_running", raw != "stopped" else {
        return nil
    }
    let parts = raw.components(separatedBy: fieldSep)
    guard parts.count >= 6 else { return nil }
    let state = cleanField(parts[0]) ?? "stopped"
    let title = cleanField(parts[1])
    guard let title else { return nil }

    let nowMs = Int64(Date().timeIntervalSince1970 * 1000.0)
    return NowPlayingOutput(
        app_name: "Music",
        player_state: state == "playing" ? "playing" : "paused",
        title: title,
        artist: cleanField(parts[2]),
        album: cleanField(parts[3]),
        duration_ms: parseDoubleMs(parts[4], scale: 1000.0),
        position_ms: parseDoubleMs(parts[5], scale: 1000.0),
        updated_at: nowMs,
        artwork_data: fetchMusicArtworkBase64(),
        artwork_url: nil
    )
}

func extractYouTubeVideoID(from urlString: String) -> String? {
    guard let url = URL(string: urlString), let host = url.host?.lowercased() else { return nil }
    if host.contains("youtube.com") {
        if let comps = URLComponents(url: url, resolvingAgainstBaseURL: false),
           let v = comps.queryItems?.first(where: { $0.name == "v" })?.value,
           !v.isEmpty {
            return v
        }
        let parts = url.path.split(separator: "/").map(String.init)
        if parts.count >= 2 && (parts[0] == "shorts" || parts[0] == "embed" || parts[0] == "live") {
            return parts[1].isEmpty ? nil : parts[1]
        }
    }
    if host == "youtu.be" {
        let id = url.path.trimmingCharacters(in: CharacterSet(charactersIn: "/"))
        return id.isEmpty ? nil : id
    }
    return nil
}

func parseBrowserMediaTitle(_ rawTitle: String) -> (title: String, artist: String?) {
    var s = rawTitle.trimmingCharacters(in: .whitespacesAndNewlines)
    if let range = s.range(of: #"^\(\d+\)\s*"#, options: .regularExpression) {
        s.removeSubrange(range)
    }
    for suffix in [
        " - YouTube Music", " - YouTube", " | SoundCloud", " - SoundCloud", " • Spotify",
        " - Twitch", " | Netflix", " - Netflix", " - Vimeo", " | Bandcamp",
        " - Tidal", " - Deezer", " - Crunchyroll", " - Kick", " - Mixcloud",
        " | Prime Video", " - Disney+", " - Hulu", " - Plex", " - Jellyfin"
    ] {
        if s.hasSuffix(suffix) {
            s = String(s.dropLast(suffix.count)).trimmingCharacters(in: .whitespacesAndNewlines)
            break
        }
    }
    if let dashRange = s.range(of: " - ") {
        let left = String(s[..<dashRange.lowerBound]).trimmingCharacters(in: .whitespacesAndNewlines)
        let right = String(s[dashRange.upperBound...]).trimmingCharacters(in: .whitespacesAndNewlines)
        if !left.isEmpty && !right.isEmpty {
            return (right, left)
        }
    }
    if let pipeRange = s.range(of: " | ") {
        let left = String(s[..<pipeRange.lowerBound]).trimmingCharacters(in: .whitespacesAndNewlines)
        let rest = String(s[pipeRange.upperBound...]).trimmingCharacters(in: .whitespacesAndNewlines)
        let artistPart = rest.components(separatedBy: " | ").first?.trimmingCharacters(in: .whitespacesAndNewlines)
        if !left.isEmpty {
            return (left, artistPart?.isEmpty == true ? nil : artistPart)
        }
    }
    return (s, nil)
}

private let mediaURLPatterns: [String] = [
    "youtube.com/watch", "youtube.com/shorts/", "music.youtube.com", "youtu.be/",
    "open.spotify.com/", "soundcloud.com/", "music.apple.com/",
    "twitch.tv/", "netflix.com/watch", "disneyplus.com/", "primevideo.com/",
    "hulu.com/watch", "max.com/", "hbomax.com/", "vimeo.com/",
    "bandcamp.com/", "mixcloud.com/", "tidal.com/", "listen.tidal.com/",
    "deezer.com/", "play.qobuz.com/", "pandora.com/", "crunchyroll.com/watch",
    "bilibili.com/video", "kick.com/", "rumble.com/", "dailymotion.com/video",
    "play.pocketcasts.com/", "overcast.fm/", "audible.com/webplayer",
    "bbc.co.uk/sounds", "jiosaavn.com/", "gaana.com/", "wynk.in/",
    "hotstar.com/", "sonyliv.com/", "zee5.com/",
    "app.plex.tv/", ":32400/web", ":8096/web"
]

func isMediaURL(_ url: String) -> Bool {
    let lower = url.lowercased()
    return mediaURLPatterns.contains { lower.contains($0) }
}

func fetchOpenGraphImage(from urlString: String) -> String? {
    guard let url = URL(string: urlString),
          let scheme = url.scheme?.lowercased(),
          scheme == "http" || scheme == "https" else {
        return nil
    }
    let config = URLSessionConfiguration.ephemeral
    config.timeoutIntervalForRequest = 1.0
    config.timeoutIntervalForResource = 1.5
    let session = URLSession(configuration: config)
    var request = URLRequest(url: url)
    request.setValue("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36", forHTTPHeaderField: "User-Agent")

    let sem = DispatchSemaphore(value: 0)
    var foundURL: String? = nil

    session.dataTask(with: request) { data, _, _ in
        defer { sem.signal() }
        guard let data = data, !data.isEmpty else { return }
        let slice = data.prefix(65536)
        guard let html = String(data: slice, encoding: .utf8) ?? String(data: slice, encoding: .isoLatin1) else { return }

        let patterns = [
            #"<meta[^>]+property=["']og:image["'][^>]+content=["']([^"']+)["']"#,
            #"<meta[^>]+content=["']([^"']+)["'][^>]+property=["']og:image["']"#,
            #"<meta[^>]+name=["']twitter:image["'][^>]+content=["']([^"']+)["']"#,
            #"<meta[^>]+content=["']([^"']+)["'][^>]+name=["']twitter:image["']"#
        ]
        for pattern in patterns {
            if let regex = try? NSRegularExpression(pattern: pattern, options: .caseInsensitive),
               let match = regex.firstMatch(in: html, range: NSRange(html.startIndex..., in: html)),
               match.numberOfRanges >= 2,
               let range = Range(match.range(at: 1), in: html) {
                let candidate = String(html[range]).trimmingCharacters(in: .whitespacesAndNewlines)
                if candidate.hasPrefix("http://") || candidate.hasPrefix("https://") {
                    foundURL = candidate
                    break
                }
            }
        }
    }.resume()

    _ = sem.wait(timeout: .now() + 1.5)
    return foundURL
}

func queryBrowserAppleScript() -> NowPlayingOutput? {
    let runningBundleIDs = Set(NSWorkspace.shared.runningApplications.compactMap { $0.bundleIdentifier })
    let browsers: [(bundleID: String, appName: String, isSafari: Bool)] = [
        ("com.google.Chrome", "Google Chrome", false),
        ("company.thebrowser.Browser", "Arc", false),
        ("com.brave.Browser", "Brave Browser", false),
        ("com.microsoft.edgemac", "Microsoft Edge", false),
        ("com.apple.Safari", "Safari", true),
    ]

    for browser in browsers where runningBundleIDs.contains(browser.bundleID) {
        let activeSource: String
        if browser.isSafari {
            activeSource = """
            tell application "\(browser.appName)"
                if (count of windows) = 0 then return ""
                set t to current tab of front window
                return (name of t as string) & "\(fieldSep)" & (URL of t as string)
            end tell
            """
        } else {
            activeSource = """
            tell application "\(browser.appName)"
                if (count of windows) = 0 then return ""
                set t to active tab of front window
                return (title of t as string) & "\(fieldSep)" & (URL of t as string)
            end tell
            """
        }

        var candidateTitle: String? = nil
        var candidateURL: String? = nil

        if let raw = runAppleScript(activeSource), !raw.isEmpty {
            let parts = raw.components(separatedBy: fieldSep)
            if parts.count >= 2, isMediaURL(parts[1]) {
                candidateTitle = parts[0]
                candidateURL = parts[1]
            }
        }

        if candidateURL == nil {
            let allTabsSource: String
            if browser.isSafari {
                allTabsSource = """
                tell application "\(browser.appName)"
                    set out to ""
                    repeat with w in windows
                        repeat with t in tabs of w
                            set out to out & (name of t as string) & "\(fieldSep)" & (URL of t as string) & linefeed
                        end repeat
                    end repeat
                    return out
                end tell
                """
            } else {
                allTabsSource = """
                tell application "\(browser.appName)"
                    set out to ""
                    repeat with w in windows
                        repeat with t in tabs of w
                            set out to out & (title of t as string) & "\(fieldSep)" & (URL of t as string) & linefeed
                        end repeat
                    end repeat
                    return out
                end tell
                """
            }
            if let raw = runAppleScript(allTabsSource), !raw.isEmpty {
                for line in raw.components(separatedBy: .newlines) where !line.isEmpty {
                    let parts = line.components(separatedBy: fieldSep)
                    if parts.count >= 2, isMediaURL(parts[1]) {
                        candidateTitle = parts[0]
                        candidateURL = parts[1]
                        break
                    }
                }
            }
        }

        if let rawTitle = candidateTitle, let urlStr = candidateURL, !rawTitle.isEmpty {
            let parsed = parseBrowserMediaTitle(rawTitle)
            guard !parsed.title.isEmpty else { continue }
            let ytID = extractYouTubeVideoID(from: urlStr)
            let artURL = ytID.map { "https://i.ytimg.com/vi/\($0)/hqdefault.jpg" } ?? fetchOpenGraphImage(from: urlStr)
            let nowMs = Int64(Date().timeIntervalSince1970 * 1000.0)
            return NowPlayingOutput(
                app_name: browser.appName,
                player_state: "playing",
                title: parsed.title,
                artist: parsed.artist,
                album: ytID != nil ? "YouTube" : nil,
                duration_ms: 0,
                position_ms: 0,
                updated_at: nowMs,
                artwork_data: nil,
                artwork_url: artURL
            )
        }
    }
    return nil
}

func fetchWithAppleScriptFallback() -> NowPlayingOutput {
    let spotify = querySpotifyAppleScript()
    if let s = spotify, s.player_state == "playing" {
        return s
    }
    let music = queryMusicAppleScript()
    if let m = music, m.player_state == "playing" {
        return m
    }
    if let browser = queryBrowserAppleScript() {
        return browser
    }
    if let s = spotify { return s }
    if let m = music { return m }

    return NowPlayingOutput(
        app_name: nil,
        player_state: "stopped",
        title: nil,
        artist: nil,
        album: nil,
        duration_ms: 0,
        position_ms: 0,
        updated_at: Int64(Date().timeIntervalSince1970 * 1000.0),
        artwork_data: nil,
        artwork_url: nil
    )
}

func sendAppleScriptCommand(_ command: String, seekSeconds: Double? = nil) -> Bool {
    let spotify = querySpotifyAppleScript()
    let music = queryMusicAppleScript()

    let targetApp: String?
    if spotify?.player_state == "playing" {
        targetApp = "Spotify"
    } else if music?.player_state == "playing" {
        targetApp = "Music"
    } else if spotify != nil {
        targetApp = "Spotify"
    } else if music != nil {
        targetApp = "Music"
    } else {
        targetApp = nil
    }

    guard let appName = targetApp else { return false }

    let verb: String
    switch command {
    case "playpause": verb = "playpause"
    case "next": verb = "next track"
    case "previous": verb = "previous track"
    case "seek":
        guard let secs = seekSeconds else { return false }
        verb = "set player position to \(max(0.0, secs))"
    default:
        return false
    }

    let script = "tell application \"\(appName)\" to \(verb)"
    var error: NSDictionary?
    guard let compiled = NSAppleScript(source: script) else { return false }
    compiled.executeAndReturnError(&error)
    return error == nil
}

// MARK: - Entry Point

let args = CommandLine.arguments
let bridge = MediaRemoteBridge()

if args.count >= 2 && args[1] != "get" {
    let cmd = args[1].lowercased()
    var seekSecs: Double? = nil
    if cmd == "seek" {
        guard args.count >= 3, let val = Double(args[2]) else {
            fputs("Usage: nowplaying seek <seconds>\n", stderr)
            exit(2)
        }
        seekSecs = val
    } else if !["playpause", "next", "previous"].contains(cmd) {
        fputs("Usage: nowplaying [get|playpause|next|previous|seek <seconds>]\n", stderr)
        exit(2)
    }

    let mrActive = bridge.fetchNowPlaying() != nil
    let ok = mrActive ? bridge.sendCommand(cmd, seekSeconds: seekSecs) : (sendAppleScriptCommand(cmd, seekSeconds: seekSecs) || bridge.sendCommand(cmd, seekSeconds: seekSecs))
    print(ok ? "{\"ok\":true}" : "{\"ok\":false}")
    exit(ok ? 0 : 1)
}

func fetchViaPerlMediaRemoteShim() -> String? {
    let exeDir = URL(fileURLWithPath: CommandLine.arguments[0]).deletingLastPathComponent()
    let dylibPath = exeDir.appendingPathComponent("libmediaremote_shim.dylib").path
    guard FileManager.default.fileExists(atPath: dylibPath) else { return nil }

    let perlCode = """
    use DynaLoader;
    my $lib = DynaLoader::dl_load_file($ARGV[0]) or exit 1;
    my $sym = DynaLoader::dl_find_symbol($lib, "mr_print_now_playing") or exit 1;
    DynaLoader::dl_install_xsub("main::mr_print", $sym);
    mr_print();
    """

    let proc = Process()
    proc.executableURL = URL(fileURLWithPath: "/usr/bin/perl")
    proc.arguments = ["-e", perlCode, dylibPath]
    let pipe = Pipe()
    proc.standardOutput = pipe
    proc.standardError = FileHandle.nullDevice

    do {
        try proc.run()
        proc.waitUntilExit()
        let data = pipe.fileHandleForReading.readDataToEndOfFile()
        let out = String(data: data, encoding: .utf8)?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        return out.hasPrefix("{") ? out : nil
    } catch {
        return nil
    }
}

if let mrOut = bridge.fetchNowPlaying() {
    let encoder = JSONEncoder()
    encoder.outputFormatting = [.withoutEscapingSlashes]
    if let data = try? encoder.encode(mrOut), let json = String(data: data, encoding: .utf8) {
        print(json)
    } else {
        print("{\"player_state\":\"stopped\",\"duration_ms\":0,\"position_ms\":0,\"updated_at\":0}")
    }
} else if let perlJson = fetchViaPerlMediaRemoteShim() {
    print(perlJson)
} else {
    let output = fetchWithAppleScriptFallback()
    let encoder = JSONEncoder()
    encoder.outputFormatting = [.withoutEscapingSlashes]
    if let data = try? encoder.encode(output), let json = String(data: data, encoding: .utf8) {
        print(json)
    } else {
        print("{\"player_state\":\"stopped\",\"duration_ms\":0,\"position_ms\":0,\"updated_at\":0}")
    }
}
