import AppKit
import CryptoKit
import Foundation
import UniformTypeIdentifiers

enum VancouverImport {
    struct Asset: Decodable {
        let name: String
        let sha256: String
        let group: String
        let inData: Bool
        let mappedSHA256: String?
        let loadBase: UInt32?

        var destination: String { inData ? "data/\(name.uppercased())" : name }
    }

    struct Profile: Decodable {
        struct Labels: Decodable {
            struct Entry: Decodable {
                let directory: Int
                let entry: Int
                let text: String
            }

            let offset: UInt64
            let size: Int
            let sha256: String
            let entries: [Entry]
        }

        let discSHA256: String
        let assets: [Asset]
        let labels: Labels
    }

    enum ImportError: LocalizedError {
        case missing(String), unsupported(String), tool(String), unmanaged
        var errorDescription: String? {
            switch self {
            case .missing(let name):
                return String(localized: "Missing game file: \(name).")
            case .unsupported(let name):
                return String(localized: "\(name) does not match the supported Vancouver 2010 retail release.")
            case .tool(let name):
                return String(localized: "Could not import the game files (\(name)).")
            case .unmanaged:
                return String(localized: "The GameData folder already exists. Move it out of Vancouver 2010 in Application Support before importing.")
            }
        }
    }

    static let marker = "PCNative Vancouver 2010 bundle assets\n"
    static let markerName = ".pcnative-vancouver-assets"
    static var root: URL {
        FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
            .appendingPathComponent("Vancouver 2010", isDirectory: true)
    }
    static var gameData: URL { root.appendingPathComponent("GameData", isDirectory: true) }
    static var state: URL { root.appendingPathComponent("State", isDirectory: true) }

    static func profile(from bundle: Bundle = .main) throws -> Profile {
        guard let url = bundle.url(forResource: "VancouverImport", withExtension: "json") else {
            throw ImportError.missing("VancouverImport.json")
        }
        return try JSONDecoder().decode(Profile.self, from: Data(contentsOf: url))
    }

    static func isReady() -> Bool {
        guard let profile = try? profile(), isManaged(gameData) else { return false }
        return profile.assets.allSatisfy {
            let url = gameData.appendingPathComponent($0.destination)
            return (try? url.resourceValues(forKeys: [.isRegularFileKey]).isRegularFile) == true
        }
    }

    private static func isManaged(_ url: URL) -> Bool {
        (try? String(contentsOf: url.appendingPathComponent(markerName), encoding: .utf8)) == marker
    }

    private static func hash(_ url: URL) throws -> String {
        let input = try FileHandle(forReadingFrom: url)
        defer { try? input.close() }
        var digest = SHA256()
        while let block = try input.read(upToCount: 1 << 20), !block.isEmpty {
            digest.update(data: block)
        }
        return hex(digest.finalize())
    }

    private static func hex(_ digest: SHA256.Digest) -> String {
        digest.map { String(format: "%02x", $0) }.joined()
    }

    private static func child(_ name: String, in directory: URL) throws -> URL? {
        let entries = try FileManager.default.contentsOfDirectory(at: directory,
            includingPropertiesForKeys: [.isSymbolicLinkKey], options: [.skipsHiddenFiles])
        let matches = entries.filter { $0.lastPathComponent.caseInsensitiveCompare(name) == .orderedSame }
        guard matches.count == 1, let match = matches.first else { return nil }
        return try match.resourceValues(forKeys: [.isSymbolicLinkKey]).isSymbolicLink == true ? nil : match
    }

    private static func installedFile(_ asset: Asset, in directory: URL) throws -> URL? {
        if asset.inData, let data = try child("data", in: directory),
           try data.resourceValues(forKeys: [.isDirectoryKey]).isDirectory == true,
           let file = try child(asset.name, in: data) {
            return file
        }
        return try child(asset.name, in: directory)
    }

    private static func installerCabinet(in directory: URL) throws -> URL? {
        let names = ["data1.cab", "data1.hdr", "data2.cab"]
        let files = try names.map { try child($0, in: directory) }
        guard files.contains(where: { $0 != nil }) else { return nil }
        for (name, file) in zip(names, files) {
            guard let file, try file.resourceValues(forKeys: [.isRegularFileKey]).isRegularFile == true else {
                throw ImportError.missing(name)
            }
        }
        return files[0]
    }

    private static func extractInstaller(_ cabinet: URL, profile: Profile, unshield: URL, to extracted: URL) throws {
        for group in Set(profile.assets.map(\.group)).sorted() {
            try run(unshield, ["-d", extracted.path, "-g", group, "x", cabinet.path])
        }
    }

    @discardableResult
    private static func run(_ tool: URL, _ arguments: [String], capture: Bool = false) throws -> Data {
        let job = Process()
        job.executableURL = tool
        job.arguments = arguments
        job.standardError = FileHandle.nullDevice
        let pipe = Pipe()
        job.standardOutput = capture ? pipe : FileHandle.nullDevice
        try job.run()
        let output = capture ? pipe.fileHandleForReading.readDataToEndOfFile() : Data()
        job.waitUntilExit()
        guard job.terminationStatus == 0 else { throw ImportError.tool(tool.lastPathComponent) }
        return output
    }

    private static func importDVD(_ iso: URL, profile: Profile, unshield: URL, to extracted: URL) throws {
        guard try hash(iso) == profile.discSHA256 else { throw ImportError.unsupported(iso.lastPathComponent) }
        let hdiutil = URL(fileURLWithPath: "/usr/bin/hdiutil")
        func plist(_ bytes: Data) throws -> [String: Any] {
            try PropertyListSerialization.propertyList(from: bytes, options: [], format: nil) as? [String: Any] ?? [:]
        }
        let info = try plist(run(hdiutil, ["info", "-plist"], capture: true))
        let images = info["images"] as? [[String: Any]] ?? []
        let imagePath = iso.resolvingSymlinksInPath().path
        let existing = images.first {
            guard let path = $0["image-path"] as? String else { return false }
            return URL(fileURLWithPath: path).resolvingSymlinksInPath().path == imagePath
        }
        let attachment = try existing ?? plist(run(hdiutil, ["attach", "-readonly", "-nobrowse", "-plist", iso.path], capture: true))
        let entities = attachment["system-entities"] as? [[String: Any]] ?? []
        let mounted = entities.first { $0["mount-point"] is String }
        defer {
            if existing == nil, let device = entities.first?["dev-entry"] as? String {
                _ = try? run(hdiutil, ["detach", device])
            }
        }
        guard let mount = mounted?["mount-point"] as? String,
              let cabinet = try installerCabinet(in: URL(fileURLWithPath: mount, isDirectory: true)) else {
            throw ImportError.missing("data1.cab")
        }
        try extractInstaller(cabinet, profile: profile, unshield: unshield, to: extracted)
    }

    static func install(_ source: URL, profile: Profile, unshield: URL, root: URL) throws {
        let files = FileManager.default
        try files.createDirectory(at: root, withIntermediateDirectories: true)
        let lock = open(root.appendingPathComponent(".import.lock").path, O_CREAT | O_NOFOLLOW | O_RDWR, S_IRUSR | S_IWUSR)
        guard lock >= 0 else { throw CocoaError(.fileWriteNoPermission) }
        defer { close(lock) }
        guard flock(lock, LOCK_EX | LOCK_NB) == 0 else {
            throw CocoaError(.fileWriteUnknown, userInfo: [NSLocalizedDescriptionKey: String(localized: "A game import is already running.")])
        }
        let target = root.appendingPathComponent("GameData", isDirectory: true)
        if files.fileExists(atPath: target.path), !isManaged(target) { throw ImportError.unmanaged }
        let staging = root.appendingPathComponent(".import-\(UUID().uuidString)", isDirectory: true)
        defer { try? files.removeItem(at: staging) }
        let game = staging.appendingPathComponent("GameData", isDirectory: true)
        let extracted = staging.appendingPathComponent("Extracted", isDirectory: true)
        try files.createDirectory(at: game.appendingPathComponent("data"), withIntermediateDirectories: true)

        let isDirectory = try source.resourceValues(forKeys: [.isDirectoryKey]).isDirectory == true
        let archives: Bool
        if !isDirectory {
            try importDVD(source, profile: profile, unshield: unshield, to: extracted)
            archives = true
        } else if try child("Vancouver.exe", in: source) == nil,
                  let cabinet = try installerCabinet(in: source) {
            try extractInstaller(cabinet, profile: profile, unshield: unshield, to: extracted)
            archives = true
        } else {
            archives = false
        }
        for asset in profile.assets {
            let input: URL?
            if archives {
                if let group = try child(asset.group, in: extracted) {
                    input = try child(asset.name, in: group)
                } else {
                    input = nil
                }
            } else {
                input = try installedFile(asset, in: source)
            }
            guard let input, try input.resourceValues(forKeys: [.isRegularFileKey]).isRegularFile == true else {
                throw ImportError.missing(asset.name)
            }
            let output = game.appendingPathComponent(asset.destination)
            try files.copyItem(at: input, to: output)
            guard try hash(output) == asset.sha256 else { throw ImportError.unsupported(asset.name) }
            try files.setAttributes([.posixPermissions: 0o644], ofItemAtPath: output.path)
            if let base = asset.loadBase, let mapped = asset.mappedSHA256, mapped != asset.sha256 {
                try rebase(output, to: base, expected: mapped)
            }
        }
        try patchLabels(game.appendingPathComponent("data/FILELIST.000"), profile.labels)
        try marker.write(to: game.appendingPathComponent(markerName), atomically: true, encoding: .utf8)
        if files.fileExists(atPath: target.path) {
            let swap = renamex_np(game.path, target.path, UInt32(RENAME_SWAP))
            guard swap == 0 else { throw CocoaError(.fileWriteUnknown) }
        } else {
            try files.moveItem(at: game, to: target)
        }
    }

    private static func rebase(_ url: URL, to base: UInt32, expected: String) throws {
        // Only the hash-pinned PCXMLParser image needs PE32 HIGHLOW relocation.
        var data = try Data(contentsOf: url)
        let pe = Int(data.u32(0x3c))
        let optional = pe + 24
        let sectionStart = optional + Int(data.u16(pe + 20))
        let sections = (0..<Int(data.u16(pe + 6))).map { sectionStart + $0 * 40 }
        func offset(_ rva: Int, size: Int, in bytes: Data) throws -> Int {
            for section in sections {
                let first = Int(bytes.u32(section + 12))
                let length = Int(bytes.u32(section + 16))
                if rva >= first && rva + size <= first + length {
                    return Int(bytes.u32(section + 20)) + rva - first
                }
            }
            throw ImportError.unsupported(url.lastPathComponent)
        }
        let delta = base &- data.u32(optional + 28)
        let directory = optional + 96 + 5 * 8
        let size = Int(data.u32(directory + 4))
        var block = try offset(Int(data.u32(directory)), size: size, in: data)
        let end = block + size
        while block < end {
            let page = Int(data.u32(block))
            let length = Int(data.u32(block + 4))
            guard length >= 8, length.isMultiple(of: 2), block + length <= end else {
                throw ImportError.unsupported(url.lastPathComponent)
            }
            for entry in stride(from: block + 8, to: block + length, by: 2) {
                let token = Int(data.u16(entry))
                if token >> 12 == 0 { continue }
                guard token >> 12 == 3 else { throw ImportError.unsupported(url.lastPathComponent) }
                let location = try offset(page + (token & 0x0fff), size: 4, in: data)
                data.setU32(data.u32(location) &+ delta, at: location)
            }
            block += length
        }
        data.setU32(base, at: optional + 28)
        guard hex(SHA256.hash(data: data)) == expected else { throw ImportError.unsupported(url.lastPathComponent) }
        try data.write(to: url, options: .atomic)
    }

    private static func patchLabels(_ url: URL, _ labels: Profile.Labels) throws {
        let file = try FileHandle(forUpdating: url)
        defer { try? file.close() }
        try file.seek(toOffset: labels.offset)
        guard var data = try file.read(upToCount: labels.size), hex(SHA256.hash(data: data)) == labels.sha256 else {
            throw ImportError.unsupported(url.lastPathComponent)
        }
        for label in labels.entries {
            let start = Int(data.u32(label.directory + 8)) + 0x800
            let limit = Int(data.u32(label.directory + 12)) + 0x800
            let size = Int(data.u32(start))
            let destination = start + size
            var text = Data((label.text + "\0").utf16.flatMap { [UInt8(truncatingIfNeeded: $0), UInt8($0 >> 8)] })
            text.append(contentsOf: repeatElement(0, count: (4 - text.count % 4) % 4))
            guard destination + text.count <= limit, data[destination..<(destination + text.count)].allSatisfy({ $0 == 0 }) else {
                throw ImportError.unsupported(url.lastPathComponent)
            }
            data.replaceSubrange(destination..<(destination + text.count), with: text)
            data.setU32(UInt32(size + text.count), at: start)
            data.setU32(UInt32(size + text.count), at: start + 4)
            let pointer = label.entry + 16
            data.setU32(UInt32(destination - pointer), at: pointer)
        }
        try file.seek(toOffset: labels.offset)
        try file.write(contentsOf: data)
    }
}

private extension Data {
    func u16(_ offset: Int) -> UInt16 {
        withUnsafeBytes { UInt16(littleEndian: $0.loadUnaligned(fromByteOffset: offset, as: UInt16.self)) }
    }

    func u32(_ offset: Int) -> UInt32 {
        withUnsafeBytes { UInt32(littleEndian: $0.loadUnaligned(fromByteOffset: offset, as: UInt32.self)) }
    }

    mutating func setU32(_ value: UInt32, at offset: Int) {
        var encoded = value.littleEndian
        Swift.withUnsafeBytes(of: &encoded) { replaceSubrange(offset..<(offset + 4), with: $0) }
    }
}

@MainActor
final class VancouverSetup: ObservableObject {
    static let shared = VancouverSetup()
    @Published private(set) var ready = VancouverImport.isReady()
    @Published private(set) var working = false

    func selectFiles(message: String) {
        let picker = NSOpenPanel()
        picker.canChooseFiles = true
        picker.canChooseDirectories = true
        picker.allowsMultipleSelection = false
        picker.allowedContentTypes = [UTType(filenameExtension: "iso") ?? .diskImage]
        picker.message = message
        guard picker.runModal() == .OK, let source = picker.url else { return }
        working = true
        Task {
            defer { working = false }
            do {
                try await Task.detached(priority: .userInitiated) {
                    let profile = try VancouverImport.profile()
                    let unshield = Bundle.main.bundleURL.appendingPathComponent("Contents/Helpers/unshield")
                    try VancouverImport.install(source, profile: profile, unshield: unshield, root: VancouverImport.root)
                }.value
                ready = VancouverImport.isReady()
            } catch {
                NSAlert(error: error).runModal()
            }
        }
    }
}
