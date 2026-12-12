import Foundation
import Observation

@MainActor @Observable
final class History {
    private let reader = TraceReader()
    private(set) var runs = [URL]()
    private(set) var directory: URL?
    private(set) var collectionReport: URL?
    private(set) var steps = [StoryStep]()
    var selection: Int?
    private var request = 0
    private var root: URL?

    var selected: StoryStep? {
        guard let selection else { return steps.last }
        return steps.last(where: { $0.id == selection })
    }

    var latestImage: StoryStep? {
        if selection != nil { return selected }
        return steps.last(where: { $0.imageURL != nil })
    }

    func load(_ url: URL?) async {
        if root != url {
            root = url
            runs = []
            begin(nil)
        }
        guard let url else { return }
        let list = await reader.runs(in: url)
        guard url == root else { return }
        runs = list
        if directory == nil { begin(list.first) }
        await refresh()
    }

    func begin(_ url: URL?) {
        request += 1
        directory = url
        collectionReport = nil
        steps = []
        selection = nil
    }

    func refresh() async {
        guard let directory else { return }
        request += 1
        let key = request
        let result = await reader.steps(in: directory)
        let report = await reader.collectionReport(in: directory)
        guard request == key else { return }
        steps = result
        collectionReport = report
    }

    func select(_ url: URL) {
        begin(url)
        Task { await refresh() }
    }
}
