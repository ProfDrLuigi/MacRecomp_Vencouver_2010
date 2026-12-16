import Foundation

@main
struct ImportCheck {
    static func main() {
        let arguments = CommandLine.arguments
        guard arguments.count == 4 else {
            FileHandle.standardError.write(Data("usage: import-check SOURCE TEST_DIRECTORY WRAPPER_APP\n".utf8))
            exit(64)
        }
        let source = URL(fileURLWithPath: arguments[1])
        let output = URL(fileURLWithPath: arguments[2], isDirectory: true)
        let wrapper = URL(fileURLWithPath: arguments[3], isDirectory: true)
        guard let app = Bundle(url: wrapper), app.bundleIdentifier == "org.pcnative.vancouver-2010.wrapper",
              output.resolvingSymlinksInPath() != VancouverImport.root.resolvingSymlinksInPath() else {
            FileHandle.standardError.write(Data("Use a signed Vancouver wrapper and a separate test directory.\n".utf8))
            exit(64)
        }
        do {
            let profile = try VancouverImport.profile(from: app)
            let helper = app.bundleURL.appendingPathComponent("Contents/Helpers/unshield")
            try VancouverImport.install(source, profile: profile, unshield: helper, root: output)
            print(output.path)
        } catch {
            FileHandle.standardError.write(Data((error.localizedDescription + "\n").utf8))
            exit(1)
        }
    }
}
