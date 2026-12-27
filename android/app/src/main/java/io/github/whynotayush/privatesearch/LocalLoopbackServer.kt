package io.github.whynotayush.privatesearch

import android.content.res.AssetManager
import org.json.JSONArray
import org.json.JSONObject
import java.io.BufferedInputStream
import java.io.ByteArrayOutputStream
import java.io.IOException
import java.io.OutputStream
import java.net.InetAddress
import java.net.ServerSocket
import java.net.Socket
import java.net.URLDecoder
import java.nio.charset.StandardCharsets
import java.util.Locale
import java.util.concurrent.Executors

/**
 * Loopback-only HTTP/1.1 server bound to 127.0.0.1:<ephemeral-port> serving the
 * compiled React SPA from assets/web/ and routing /api/v1/ requests directly to LocalSearchEngine.
 * Validates Host & Origin headers to prevent cross-origin CSRF from other apps/tabs.
 */
class LocalLoopbackServer(
    private val assets: AssetManager,
    private val engine: LocalSearchEngine,
) {
    private var serverSocket: ServerSocket? = null
    private val executor = Executors.newCachedThreadPool()

    @Volatile
    private var running = false

    val port: Int
        get() = serverSocket?.localPort ?: 0

    val baseUrl: String
        get() = "http://127.0.0.1:$port"

    fun start(): Int {
        if (running) return port
        val socket = ServerSocket(0, 24, InetAddress.getByName("127.0.0.1"))
        serverSocket = socket
        running = true
        executor.execute {
            while (running) {
                try {
                    val client = socket.accept()
                    executor.execute { handleClient(client) }
                } catch (_: IOException) {
                    if (!running) break
                }
            }
        }
        return socket.localPort
    }

    fun stop() {
        running = false
        runCatching { serverSocket?.close() }
        executor.shutdownNow()
    }

    private fun handleClient(socket: Socket) {
        socket.soTimeout = 10_000
        try {
            val input = BufferedInputStream(socket.getInputStream())
            val output = socket.getOutputStream()

            val headerBytes = readUntilHeaderEnd(input) ?: return
            val headerText = headerBytes.toString(StandardCharsets.ISO_8859_1.name())
            val lines = headerText.split("\r\n")
            if (lines.isEmpty()) return

            val reqParts = lines[0].split(' ')
            if (reqParts.size < 2) return
            val method = reqParts[0].uppercase(Locale.US)
            val fullTarget = reqParts[1]

            val headers = mutableMapOf<String, String>()
            for (i in 1 until lines.size) {
                val line = lines[i]
                val colon = line.indexOf(':')
                if (colon > 0) {
                    headers[line.substring(0, colon).trim().lowercase(Locale.US)] =
                        line.substring(colon + 1).trim()
                }
            }

            // Enforce loopback Host & Origin strictly (blocks DNS rebinding & cross-app CSRF)
            val expectedHost = "127.0.0.1:$port"
            val host = headers["host"].orEmpty()
            if (host != expectedHost) {
                writeText(output, 403, "Forbidden", "text/plain", "Invalid host header")
                return
            }
            val origin = headers["origin"]
            if (origin != null && origin != "http://$expectedHost") {
                writeText(output, 403, "Forbidden", "text/plain", "Cross-origin rejected")
                return
            }

            val contentLength = headers["content-length"]?.toIntOrNull()?.coerceIn(0, 8 * 1024 * 1024) ?: 0
            val body = ByteArray(contentLength)
            var readTotal = 0
            while (readTotal < contentLength) {
                val n = input.read(body, readTotal, contentLength - readTotal)
                if (n <= 0) break
                readTotal += n
            }

            val qIdx = fullTarget.indexOf('?')
            val path = if (qIdx >= 0) fullTarget.substring(0, qIdx) else fullTarget
            val queryStr = if (qIdx >= 0) fullTarget.substring(qIdx + 1) else ""
            val queryParams = parseQueryParams(queryStr)

            if (path.startsWith("/api/v1/")) {
                handleApi(method, path, queryParams, headers, body, output)
            } else {
                serveAsset(path, output)
            }
        } catch (_: Exception) {
            // Connection reset or timeout
        } finally {
            runCatching { socket.close() }
        }
    }

    private fun handleApi(
        method: String,
        path: String,
        q: Map<String, String>,
        headers: Map<String, String>,
        body: ByteArray,
        output: OutputStream,
    ) {
        try {
            when {
                path == "/api/v1/health" && method == "GET" ->
                    writeJson(output, 200, engine.healthJson())

                path == "/api/v1/settings" && method == "GET" ->
                    writeJson(output, 200, engine.settingsJson())

                path == "/api/v1/settings" && (method == "PUT" || method == "PATCH") ->
                    writeJson(output, 200, engine.updateSettings(parseJsonObj(body)))

                path == "/api/v1/stats" && method == "GET" ->
                    writeJson(output, 200, engine.statsJson())

                path == "/api/v1/search" && method == "GET" -> {
                    val res = engine.search(
                        rawQuery = q["q"].orEmpty(),
                        vertical = q["vertical"] ?: "all",
                        domainFilter = q["domain"].orEmpty(),
                        langFilter = q["language"].orEmpty(),
                        sort = q["sort"] ?: "relevance",
                        page = q["page"]?.toIntOrNull() ?: 1,
                        pageSize = q["page_size"]?.toIntOrNull() ?: 10,
                        privateMode = q["private"] == "true" || q["private"] == "1",
                        explain = q["explain"] != "false",
                    )
                    writeJson(output, 200, res)
                }

                path == "/api/v1/search" && method == "POST" -> {
                    val p = parseJsonObj(body)
                    val res = engine.search(
                        rawQuery = p.optString("q"),
                        vertical = p.optString("vertical", "all"),
                        domainFilter = p.optString("domain"),
                        langFilter = p.optString("language"),
                        sort = p.optString("sort", "relevance"),
                        page = p.optInt("page", 1),
                        pageSize = p.optInt("page_size", 10),
                        privateMode = p.optBoolean("private_mode", true),
                        explain = p.optBoolean("explain", true),
                    )
                    writeJson(output, 200, res)
                }

                path == "/api/v1/suggest" && method == "GET" ->
                    writeJson(output, 200, JSONObject().put("query", q["q"].orEmpty()).put("suggestions", JSONArray()))

                path == "/api/v1/ingest/starter-pack" && method == "POST" ->
                    writeJson(output, 201, engine.ingestStarterPack())

                path == "/api/v1/ingest/upload" && method == "POST" -> {
                    val ct = headers["content-type"].orEmpty()
                    val (filename, fileBytes) = extractMultipartFile(ct, body)
                    if (fileBytes == null) {
                        writeJson(output, 400, JSONObject().put("detail", "No file field found in multipart upload."))
                    } else {
                        writeJson(output, 201, engine.ingestUploadedFile(filename, fileBytes))
                    }
                }

                path == "/api/v1/crawl/jobs" && method == "POST" ->
                    writeJson(output, 201, engine.startCrawlJob(parseJsonObj(body)))

                path == "/api/v1/crawl/jobs" && method == "GET" ->
                    writeJsonArray(output, 200, engine.listCrawlJobs())

                path.startsWith("/api/v1/documents/") && method == "GET" -> {
                    val id = path.removePrefix("/api/v1/documents/").toLongOrNull()
                    val doc = if (id != null) engine.getDocumentDetail(id) else null
                    if (doc != null) writeJson(output, 200, doc)
                    else writeJson(output, 404, JSONObject().put("detail", "Document not found"))
                }

                path.startsWith("/api/v1/documents/") && method == "DELETE" -> {
                    val id = path.removePrefix("/api/v1/documents/").toLongOrNull()
                    if (id != null && engine.deleteDocument(id)) writeEmpty(output, 204, "No Content")
                    else writeJson(output, 404, JSONObject().put("detail", "Document not found"))
                }

                path == "/api/v1/bookmarks" && method == "GET" ->
                    writeJsonArray(output, 200, engine.listBookmarks(q["q"].orEmpty()))

                path == "/api/v1/bookmarks" && method == "POST" ->
                    writeJson(output, 201, engine.createBookmark(parseJsonObj(body)))

                path.startsWith("/api/v1/bookmarks/") && method == "DELETE" -> {
                    val id = path.removePrefix("/api/v1/bookmarks/").toLongOrNull()
                    if (id != null && engine.deleteBookmark(id)) writeEmpty(output, 204, "No Content")
                    else writeJson(output, 404, JSONObject().put("detail", "Bookmark not found"))
                }

                path == "/api/v1/export" -> {
                    val p = if (method == "POST") parseJsonObj(body) else JSONObject()
                    val query = if (method == "POST") p.optString("q") else q["q"].orEmpty()
                    val format = (if (method == "POST") p.optString("format", "json") else q["format"] ?: "json").lowercase(Locale.US)
                    val res = engine.search(rawQuery = query, pageSize = 50, explain = false)
                    if (format == "csv") {
                        val sb = StringBuilder("title,url,domain,score\n")
                        val arr = res.optJSONArray("results") ?: JSONArray()
                        for (i in 0 until arr.length()) {
                            val r = arr.getJSONObject(i)
                            sb.append(csvEscape(r.optString("title"))).append(',')
                                .append(csvEscape(r.optString("url"))).append(',')
                                .append(csvEscape(r.optString("domain"))).append(',')
                                .append(r.optDouble("score", 0.0)).append('\n')
                        }
                        writeText(output, 200, "OK", "text/csv; charset=utf-8", sb.toString())
                    } else {
                        writeJson(output, 200, res)
                    }
                }

                // Graceful empty stubs for server-only optional panels
                path in setOf(
                    "/api/v1/history",
                    "/api/v1/collections",
                    "/api/v1/sources",
                    "/api/v1/saved-searches",
                    "/api/v1/sessions",
                    "/api/v1/admin/audit",
                    "/api/v1/admin/keys",
                    "/api/v1/federation/peers",
                ) && method == "GET" -> writeJsonArray(output, 200, JSONArray())

                path == "/api/v1/history" && method == "DELETE" ->
                    writeJson(output, 200, JSONObject().put("deleted_count", 0))

                else ->
                    writeJson(output, 404, JSONObject().put("detail", "Not available in offline standalone mode"))
            }
        } catch (ex: Exception) {
            writeJson(output, 500, JSONObject().put("detail", ex.message ?: "Internal error"))
        }
    }

    private fun serveAsset(rawPath: String, output: OutputStream) {
        val trimmed = rawPath.removePrefix("/")
        val segments = trimmed.split('/').filter { it.isNotEmpty() }
        if (segments.any { it == "." || it == ".." || it.contains('\\') }) {
            writeText(output, 400, "Bad Request", "text/plain", "Invalid path")
            return
        }
        val candidate = if (segments.isEmpty()) "index.html" else segments.joinToString("/")
        val assetPath = when {
            assetExists("web/$candidate") -> "web/$candidate"
            !candidate.contains('.') -> "web/index.html"
            else -> {
                writeText(output, 404, "Not Found", "text/plain", "Not found")
                return
            }
        }
        val bytes = assets.open(assetPath).use { it.readBytes() }
        val mime = guessMime(assetPath)
        writeBytes(output, 200, "OK", mime, bytes)
    }

    private fun assetExists(path: String): Boolean =
        try {
            assets.open(path).use { true }
        } catch (_: IOException) {
            false
        }

    private fun extractMultipartFile(contentType: String, body: ByteArray): Pair<String, ByteArray?> {
        val bMatch = Regex("boundary=([^;\\s]+)").find(contentType) ?: return Pair("upload.txt", null)
        val boundary = bMatch.groupValues[1].trim('"')
        val marker = "--$boundary".toByteArray(StandardCharsets.ISO_8859_1)
        var pos = indexOfBytes(body, marker, 0)
        while (pos >= 0) {
            val partStart = pos + marker.size
            if (partStart + 2 <= body.size && body[partStart] == '-'.code.toByte() && body[partStart + 1] == '-'.code.toByte()) {
                break
            }
            val nextBoundary = indexOfBytes(body, marker, partStart)
            if (nextBoundary < 0) break
            val headerEnd = indexOfBytes(body, "\r\n\r\n".toByteArray(StandardCharsets.ISO_8859_1), partStart)
            if (headerEnd in partStart until nextBoundary) {
                val partHeaders = String(body, partStart, headerEnd - partStart, StandardCharsets.UTF_8)
                if (partHeaders.contains("filename=", ignoreCase = true)) {
                    val name = Regex("filename=\"([^\"]+)\"").find(partHeaders)?.groupValues?.get(1) ?: "upload.txt"
                    val dataStart = headerEnd + 4
                    val dataEnd = if (nextBoundary >= 2 && body[nextBoundary - 2] == '\r'.code.toByte() && body[nextBoundary - 1] == '\n'.code.toByte()) {
                        nextBoundary - 2
                    } else nextBoundary
                    if (dataEnd >= dataStart) {
                        return Pair(name, body.copyOfRange(dataStart, dataEnd))
                    }
                }
            }
            pos = nextBoundary
        }
        return Pair("upload.txt", null)
    }

    private fun indexOfBytes(haystack: ByteArray, needle: ByteArray, from: Int): Int {
        outer@ for (i in from..(haystack.size - needle.size)) {
            for (j in needle.indices) {
                if (haystack[i + j] != needle[j]) continue@outer
            }
            return i
        }
        return -1
    }

    private fun readUntilHeaderEnd(input: BufferedInputStream): ByteArrayOutputStream? {
        val out = ByteArrayOutputStream()
        var matched = 0
        val seq = byteArrayOf('\r'.code.toByte(), '\n'.code.toByte(), '\r'.code.toByte(), '\n'.code.toByte())
        while (out.size() < 32_768) {
            val b = input.read()
            if (b < 0) return if (out.size() == 0) null else out
            out.write(b)
            matched = if (b.toByte() == seq[matched]) matched + 1 else if (b.toByte() == '\r'.code.toByte()) 1 else 0
            if (matched == 4) return out
        }
        return null
    }

    private fun parseQueryParams(raw: String): Map<String, String> {
        if (raw.isEmpty()) return emptyMap()
        val out = mutableMapOf<String, String>()
        for (pair in raw.split('&')) {
            val eq = pair.indexOf('=')
            if (eq > 0) {
                val k = URLDecoder.decode(pair.substring(0, eq), "UTF-8")
                val v = URLDecoder.decode(pair.substring(eq + 1), "UTF-8")
                out[k] = v
            }
        }
        return out
    }

    private fun parseJsonObj(body: ByteArray): JSONObject {
        val text = String(body, StandardCharsets.UTF_8).trim()
        return if (text.isEmpty()) JSONObject() else runCatching { JSONObject(text) }.getOrDefault(JSONObject())
    }

    private fun writeJson(out: OutputStream, status: Int, obj: JSONObject) =
        writeText(out, status, statusReason(status), "application/json; charset=utf-8", obj.toString())

    private fun writeJsonArray(out: OutputStream, status: Int, arr: JSONArray) =
        writeText(out, status, statusReason(status), "application/json; charset=utf-8", arr.toString())

    private fun writeText(out: OutputStream, status: Int, reason: String, mime: String, body: String) =
        writeBytes(out, status, reason, mime, body.toByteArray(StandardCharsets.UTF_8))

    private fun writeEmpty(out: OutputStream, status: Int, reason: String) =
        writeBytes(out, status, reason, "text/plain", ByteArray(0))

    private fun writeBytes(out: OutputStream, status: Int, reason: String, mime: String, bytes: ByteArray) {
        val header = buildString {
            append("HTTP/1.1 ").append(status).append(' ').append(reason).append("\r\n")
            append("Content-Type: ").append(mime).append("\r\n")
            append("Content-Length: ").append(bytes.size).append("\r\n")
            append("Cache-Control: no-store\r\n")
            append("X-Content-Type-Options: nosniff\r\n")
            append("Referrer-Policy: no-referrer\r\n")
            append("Content-Security-Policy: default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; font-src 'self' data:; connect-src 'self' http: https:; object-src 'none'; frame-ancestors 'none'; base-uri 'self'\r\n")
            append("Connection: close\r\n\r\n")
        }
        out.write(header.toByteArray(StandardCharsets.ISO_8859_1))
        if (bytes.isNotEmpty()) out.write(bytes)
        out.flush()
    }

    private fun statusReason(code: Int): String = when (code) {
        200 -> "OK"
        201 -> "Created"
        204 -> "No Content"
        400 -> "Bad Request"
        403 -> "Forbidden"
        404 -> "Not Found"
        else -> "Internal Server Error"
    }

    private fun guessMime(path: String): String {
        val lower = path.lowercase(Locale.US)
        return when {
            lower.endsWith(".html") -> "text/html; charset=utf-8"
            lower.endsWith(".js") || lower.endsWith(".mjs") -> "application/javascript; charset=utf-8"
            lower.endsWith(".css") -> "text/css; charset=utf-8"
            lower.endsWith(".svg") -> "image/svg+xml"
            lower.endsWith(".png") -> "image/png"
            lower.endsWith(".jpg") || lower.endsWith(".jpeg") -> "image/jpeg"
            lower.endsWith(".webp") -> "image/webp"
            lower.endsWith(".json") -> "application/json; charset=utf-8"
            lower.endsWith(".webmanifest") -> "application/manifest+json; charset=utf-8"
            lower.endsWith(".xml") -> "application/xml; charset=utf-8"
            lower.endsWith(".woff2") -> "font/woff2"
            else -> "application/octet-stream"
        }
    }

    private fun csvEscape(value: String): String =
        "\"" + value.replace("\"", "\"\"") + "\""
}
