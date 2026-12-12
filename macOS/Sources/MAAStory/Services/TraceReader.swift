import Foundation

/// 只缓存正在浏览的一轮。刷新时从上次的字节位置继续，避免每步重读整个日志。
actor TraceReader {
    private let decoder = JSONDecoder()
    private let files = FileManager.default
    private var currentFile: URL?
    private var inode: UInt64?
    private var modified: Date?
    private var offset: UInt64 = 0
    private var pending = Data()
    private var records: [StoryStep] = []
    private var withImage = IndexSet()

    func runs(in root: URL) -> [URL] {
        let runs = root.appendingPathComponent("runs", isDirectory: true)
        guard isDirectory(runs),
              let contents = try? files.contentsOfDirectory(at: runs, includingPropertiesForKeys: nil)
        else { return [] }
        return contents.filter {
            $0.lastPathComponent.range(of: #"^[0-9]{8}_[0-9]{6}(_[0-9]{2,})?$"#, options: .regularExpression) != nil
                && isDirectory($0) && $0.appendingPathComponent("trace.jsonl").isLocalFile
        }.map {
            // FileManager may expand /var to /private/var when listing a directory.
            // Keep the same root spelling as the authenticated run event, after rejecting symlinks.
            runs.appendingPathComponent($0.lastPathComponent, isDirectory: true)
        }.sorted {
            $0.lastPathComponent.compare($1.lastPathComponent, options: .numeric) == .orderedDescending
        }
    }

    func collectionReport(in directory: URL) -> URL? {
        let report = directory.appendingPathComponent("collection.json")
        return isDirectory(directory) && report.isLocalFile ? report : nil
    }

    func steps(in directory: URL) -> [StoryStep] {
        let file = directory.appendingPathComponent("trace.jsonl")
        guard isDirectory(directory),
              let info = try? files.attributesOfItem(atPath: file.path),
              info[.type] as? FileAttributeType == .typeRegular,
              let size = (info[.size] as? NSNumber)?.uint64Value
        else {
            reset()
            return []
        }
        let id = (info[.systemFileNumber] as? NSNumber)?.uint64Value
        let date = info[.modificationDate] as? Date
        if file != currentFile || inode != id || size < offset || (size == offset && modified != date) {
            reset()
            currentFile = file
            inode = id
        }
        modified = date

        // Python 滚动清理旧图，只有上次仍有截图的步骤需要复查。
        for index in withImage where records[index].imageURL?.isLocalFile != true {
            records[index].imageURL = nil
            withImage.remove(index)
        }
        guard size > offset, let handle = try? FileHandle(forReadingFrom: file) else { return records }
        defer { try? handle.close() }
        do {
            try handle.seek(toOffset: offset)
            while offset < size {
                let count = Int(min(size - offset, 64 * 1024))
                guard let block = try handle.read(upToCount: count), !block.isEmpty else { break }
                let newBytes = pending.endIndex
                pending.append(block)
                offset += UInt64(block.count)
                var start = pending.startIndex
                for end in newBytes..<pending.endIndex where pending[end] == 0x0A {
                    append(pending[start..<end], in: directory)
                    start = end + 1
                }
                if start > pending.startIndex { pending = Data(pending[start...]) }
            }
            // 最后一行允许没有换行符。只接受完整的 JSON，下次追加换行时由步号去重。
            if pending.last == 0x7D { append(pending, in: directory) }
        } catch {
            // 暂时读取失败时保留完整记录，下次刷新从最后一个成功读取的位置继续。
            return records
        }
        return records
    }

    func reset() {
        currentFile = nil
        inode = nil
        modified = nil
        offset = 0
        pending = Data()
        records = []
        withImage = []
    }

    private func append(_ data: Data, in directory: URL) {
        guard let line = try? decoder.decode(TraceLine.self, from: data),
              line.step > (records.last?.id ?? 0) else { return }
        let step = line.storyStep(in: directory)
        if step.imageURL != nil { withImage.insert(records.count) }
        records.append(step)
    }

    private func isDirectory(_ url: URL) -> Bool {
        (try? files.attributesOfItem(atPath: url.path)[.type] as? FileAttributeType) == .typeDirectory
    }
}
