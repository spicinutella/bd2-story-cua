import Foundation
import XCTest
@testable import MAAStory

final class ModelCatalogTests: XCTestCase {
    func testNormalizationAndCustomAPIPaths() throws {
        for (input, expected) in [
            ("  http://127.0.0.1:1109/ \n", "http://127.0.0.1:1109/v1"),
            ("http://localhost:1234/models", "http://localhost:1234/v1"),
            ("http://[::1]:8000/chat/completions/", "http://[::1]:8000/v1"),
            ("https://api.example.test/openai/v1/models///", "https://api.example.test/openai/v1"),
            ("https://api.example.test/my%20proxy/chat/completions", "https://api.example.test/my%20proxy"),
            ("https://api.example.test/v2/models/list/", "https://api.example.test/v2/models/list"),
            ("http://192.168.1.12:8000", "http://192.168.1.12:8000/v1"),
        ] {
            let base = try ModelCatalog.baseURL(input)
            XCTAssertEqual(base.absoluteString, expected)
            XCTAssertEqual(try ModelCatalog.baseURL(base.absoluteString), base)
        }
    }

    func testRejectAmbiguousOrSensitiveAddresses() {
        for value in [
            "", "/v1", "localhost:1109", "file:///etc", "ftp://example.test",
            "https:///v1", "https://:1109/v1", "https://example.test:65536",
            "http://localhost:", "http://localhost:0", "http://localhost:xyz",
            "https://user:password@example.test", "https://user@example.test",
            "https://@example.test", "https://example.test/v1?key=bad",
            "https://example.test/v1#", "https://localhost%40example.test/v1",
            "http://localhost/v1\n/models"
        ] {
            XCTAssertThrowsError(try ModelCatalog.baseURL(value), value)
        }
    }

    func testLocalRequiresAnExactHostMatch() throws {
        for host in ["LOCALHOST", "127.0.0.1", "[::1]"] {
            XCTAssertTrue(ModelCatalog.isLocal(try ModelCatalog.baseURL("http://\(host):1109/v1")))
        }
        for host in ["localhost.example.test", "127.0.0.1.example.test", "192.168.0.1", "[::2]"] {
            XCTAssertFalse(ModelCatalog.isLocal(try ModelCatalog.baseURL("http://\(host)/localhost")))
        }
    }

    func testModelRequestKeepsCredentialsOutOfURL() throws {
        let base = try ModelCatalog.baseURL("https://api.example.test/openai/v1/chat/completions")
        let request = try ModelCatalog.request(base: base, key: " example ")
        XCTAssertEqual(request.httpMethod, "GET")
        XCTAssertEqual(request.url?.absoluteString, "https://api.example.test/openai/v1/models")
        XCTAssertEqual(request.value(forHTTPHeaderField: "Authorization"), "Bearer example")
        XCTAssertNil(try ModelCatalog.request(base: base, key: "  ").value(forHTTPHeaderField: "Authorization"))
        XCTAssertThrowsError(try ModelCatalog.request(base: base, key: "invalid\r\nX-Header: abc"))
    }

    func testParseModelIDsAndEmptyCatalog() throws {
        let data = Data(#"{"data":[{"id":"z/model"},{"id":"a"},{"id":"a"},{},{"id":" "},{"id":"bad\nid"}]}"#.utf8)
        XCTAssertEqual(try ModelCatalog.parse(data, status: 200), ["a", "z/model"])
        XCTAssertEqual(try ModelCatalog.parse(Data(#"{"data":[]}"#.utf8), status: 200), [])
    }

    func testErrorsDoNotDisplayResponseBody() {
        let response = Data(#"{"detail":"private information"}"#.utf8)
        for status in [200, 302, 401, 403, 404, 429, 500] {
            XCTAssertThrowsError(try ModelCatalog.parse(response, status: status)) { error in
                XCTAssertFalse(error.localizedDescription.contains("private information"))
                XCTAssertNotNil(error as? LocalizedError)
            }
        }
    }
}
