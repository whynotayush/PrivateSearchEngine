package io.github.whynotayush.privatesearch

import android.annotation.SuppressLint
import android.app.Activity
import android.app.AlertDialog
import android.content.ActivityNotFoundException
import android.content.Intent
import android.content.res.Configuration
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.text.InputType
import android.text.TextUtils
import android.util.TypedValue
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.webkit.GeolocationPermissions
import android.webkit.PermissionRequest
import android.webkit.WebChromeClient
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebSettings
import android.webkit.WebStorage
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.Button
import android.widget.CheckBox
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.TextView
import android.widget.Toast
import android.window.OnBackInvokedCallback
import android.window.OnBackInvokedDispatcher
import java.io.ByteArrayInputStream
import java.io.IOException
import java.net.URI
import java.util.Locale

class MainActivity : Activity() {

    private lateinit var webView: WebView
    private lateinit var statusView: TextView
    private lateinit var rootLayout: LinearLayout
    private lateinit var topBar: LinearLayout
    private var backCallback: OnBackInvokedCallback? = null

    private val prefs by lazy { getSharedPreferences(PREFS_NAME, MODE_PRIVATE) }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        val isDark = (resources.configuration.uiMode and Configuration.UI_MODE_NIGHT_MASK) ==
            Configuration.UI_MODE_NIGHT_YES

        rootLayout = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(if (isDark) COLOR_BG_DARK else COLOR_BG_LIGHT)
            layoutParams = ViewGroup.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.MATCH_PARENT,
            )
        }

        topBar = buildTopBar(isDark)
        webView = buildWebView()
        rootLayout.addView(topBar)
        rootLayout.addView(
            webView,
            LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f),
        )
        setContentView(rootLayout)

        // Respect Android 15 edge-to-edge system bars cleanly
        rootLayout.setOnApplyWindowInsetsListener { view, insets ->
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
                val bars = insets.getInsets(android.view.WindowInsets.Type.systemBars())
                view.setPadding(bars.left, bars.top, bars.right, bars.bottom)
            } else {
                @Suppress("DEPRECATION")
                view.setPadding(
                    insets.systemWindowInsetLeft,
                    insets.systemWindowInsetTop,
                    insets.systemWindowInsetRight,
                    insets.systemWindowInsetBottom,
                )
            }
            insets
        }

        registerBackHandler()

        if (savedInstanceState != null) {
            webView.restoreState(savedInstanceState)
            updateStatusBadge()
        } else {
            loadStartDestination()
        }
    }

    private fun buildTopBar(isDark: Boolean): LinearLayout {
        val bar = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setBackgroundColor(if (isDark) COLOR_SURFACE_DARK else COLOR_SURFACE_LIGHT)
            setPadding(dp(12), dp(6), dp(8), dp(6))
            layoutParams = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT,
            )
        }

        val titleCol = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f)
        }

        val title = TextView(this).apply {
            text = getString(R.string.app_name)
            setTextColor(if (isDark) COLOR_TEXT_DARK else COLOR_TEXT_LIGHT)
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 14f)
            typeface = Typeface.DEFAULT_BOLD
            maxLines = 1
            ellipsize = TextUtils.TruncateAt.END
        }

        statusView = TextView(this).apply {
            setTextColor(if (isDark) COLOR_MUTED_DARK else COLOR_MUTED_LIGHT)
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 11f)
            maxLines = 1
            ellipsize = TextUtils.TruncateAt.END
        }

        titleCol.addView(title)
        titleCol.addView(statusView)
        bar.addView(titleCol)

        bar.addView(makeBarButton(getString(R.string.btn_home), isDark) { loadStartDestination() })
        bar.addView(makeBarButton(getString(R.string.btn_reload), isDark) { webView.reload() })
        bar.addView(makeBarButton(getString(R.string.btn_server), isDark) { showServerDialog() })

        return bar
    }

    private fun makeBarButton(label: String, isDark: Boolean, onClick: () -> Unit): Button {
        return Button(this).apply {
            text = label
            isAllCaps = false
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 12f)
            setTextColor(if (isDark) COLOR_TEXT_DARK else COLOR_TEXT_LIGHT)
            background = GradientDrawable().apply {
                cornerRadius = dp(6).toFloat()
                setColor(if (isDark) COLOR_BTN_DARK else COLOR_BTN_LIGHT)
            }
            minWidth = 0
            minimumWidth = 0
            minHeight = dp(32)
            minimumHeight = dp(32)
            setPadding(dp(10), dp(4), dp(10), dp(4))
            layoutParams = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT,
                ViewGroup.LayoutParams.WRAP_CONTENT,
            ).apply { marginStart = dp(6) }
            setOnClickListener { onClick() }
        }
    }

    @SuppressLint("SetJavaScriptEnabled")
    private fun buildWebView(): WebView {
        return WebView(this).apply {
            settings.apply {
                javaScriptEnabled = true
                domStorageEnabled = true
                allowFileAccess = false
                allowContentAccess = false
                @Suppress("DEPRECATION")
                allowFileAccessFromFileURLs = false
                @Suppress("DEPRECATION")
                allowUniversalAccessFromFileURLs = false
                mixedContentMode = WebSettings.MIXED_CONTENT_NEVER_ALLOW
                safeBrowsingEnabled = true
                setGeolocationEnabled(false)
                mediaPlaybackRequiresUserGesture = true
                cacheMode = WebSettings.LOAD_DEFAULT
                builtInZoomControls = false
                displayZoomControls = false
                userAgentString = "$userAgentString PrivateSearchAndroid/0.7.0"
            }

            webChromeClient = object : WebChromeClient() {
                override fun onPermissionRequest(request: PermissionRequest?) {
                    request?.deny()
                }

                override fun onGeolocationPermissionsShowPrompt(
                    origin: String?,
                    callback: GeolocationPermissions.Callback?,
                ) {
                    callback?.invoke(origin, false, false)
                }
            }

            webViewClient = object : WebViewClient() {
                override fun shouldInterceptRequest(
                    view: WebView?,
                    request: WebResourceRequest?,
                ): WebResourceResponse? {
                    val uri = request?.url ?: return null
                    if (uri.scheme == "https" && uri.host == ASSET_HOST) {
                        return serveBundledAsset(uri)
                    }
                    return null
                }

                override fun shouldOverrideUrlLoading(
                    view: WebView?,
                    request: WebResourceRequest?,
                ): Boolean {
                    val uri = request?.url ?: return true
                    val scheme = uri.scheme?.lowercase(Locale.US) ?: return true
                    if (scheme != "http" && scheme != "https") {
                        return true
                    }
                    if (isAllowedInAppOrigin(uri)) {
                        return false
                    }
                    openExternally(uri)
                    return true
                }

                override fun onPageFinished(view: WebView?, url: String?) {
                    super.onPageFinished(view, url)
                    injectConfiguredServerOrigin(url)
                    updateStatusBadge()
                }

                override fun onReceivedError(
                    view: WebView?,
                    request: WebResourceRequest?,
                    error: WebResourceError?,
                ) {
                    if (request?.isForMainFrame == true) {
                        val failingUrl = request.url?.toString().orEmpty()
                        val desc = error?.description?.toString().orEmpty()
                        renderOfflineErrorPage(failingUrl, desc)
                    }
                }
            }
        }
    }

    private fun serveBundledAsset(uri: Uri): WebResourceResponse {
        val rawPath = uri.path.orEmpty().removePrefix("/")
        val segments = rawPath.split("/").filter { it.isNotEmpty() }
        if (segments.any { it == "." || it == ".." || it.contains('\\') }) {
            return WebResourceResponse(
                "text/plain",
                "utf-8",
                400,
                "Bad Request",
                securityHeaders(),
                ByteArrayInputStream("Invalid asset path".toByteArray()),
            )
        }
        val candidate = if (segments.isEmpty()) "index.html" else segments.joinToString("/")
        val finalPath = if (assetExists("web/$candidate")) {
            "web/$candidate"
        } else if (!candidate.startsWith("api/") && !candidate.contains('.')) {
            "web/index.html"
        } else {
            return WebResourceResponse(
                "text/plain",
                "utf-8",
                404,
                "Not Found",
                securityHeaders(),
                ByteArrayInputStream("Asset not found".toByteArray()),
            )
        }

        return try {
            val stream = assets.open(finalPath)
            val mime = guessMimeType(finalPath)
            WebResourceResponse(mime, "utf-8", 200, "OK", securityHeaders(), stream)
        } catch (_: IOException) {
            WebResourceResponse(
                "text/plain",
                "utf-8",
                404,
                "Not Found",
                securityHeaders(),
                ByteArrayInputStream("Asset not found".toByteArray()),
            )
        }
    }

    private fun assetExists(path: String): Boolean {
        return try {
            assets.open(path).use { true }
        } catch (_: IOException) {
            false
        }
    }

    private fun securityHeaders(): Map<String, String> = mapOf(
        "Content-Security-Policy" to
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; " +
            "img-src 'self' data: blob:; font-src 'self' data:; " +
            "connect-src 'self' http: https:; object-src 'none'; " +
            "frame-ancestors 'none'; base-uri 'self'",
        "X-Content-Type-Options" to "nosniff",
        "Referrer-Policy" to "no-referrer",
        "Cache-Control" to "no-store",
    )

    private fun guessMimeType(path: String): String {
        val lower = path.lowercase(Locale.US)
        return when {
            lower.endsWith(".html") -> "text/html"
            lower.endsWith(".js") || lower.endsWith(".mjs") -> "application/javascript"
            lower.endsWith(".css") -> "text/css"
            lower.endsWith(".svg") -> "image/svg+xml"
            lower.endsWith(".png") -> "image/png"
            lower.endsWith(".jpg") || lower.endsWith(".jpeg") -> "image/jpeg"
            lower.endsWith(".webp") -> "image/webp"
            lower.endsWith(".json") -> "application/json"
            lower.endsWith(".webmanifest") -> "application/manifest+json"
            lower.endsWith(".xml") -> "application/xml"
            lower.endsWith(".woff2") -> "font/woff2"
            lower.endsWith(".wasm") -> "application/wasm"
            else -> "application/octet-stream"
        }
    }

    private fun configuredServerUrl(): String = prefs.getString(KEY_SERVER_URL, "").orEmpty().trim()

    private fun isDirectMode(): Boolean = prefs.getBoolean(KEY_DIRECT_MODE, true)

    private fun isAllowedInAppOrigin(uri: Uri): Boolean {
        if (uri.scheme == "https" && uri.host == ASSET_HOST) {
            return true
        }
        val configured = configuredServerUrl()
        if (configured.isBlank()) return false
        val parsed = runCatching { Uri.parse(configured) }.getOrNull() ?: return false
        return uri.scheme.equals(parsed.scheme, ignoreCase = true) &&
            uri.host.equals(parsed.host, ignoreCase = true) &&
            effectivePort(uri) == effectivePort(parsed)
    }

    private fun effectivePort(uri: Uri): Int {
        if (uri.port != -1) return uri.port
        return if (uri.scheme.equals("https", ignoreCase = true)) 443 else 80
    }

    private fun loadStartDestination() {
        val serverUrl = configuredServerUrl()
        if (serverUrl.isNotBlank() && isDirectMode()) {
            webView.loadUrl(serverUrl)
        } else {
            webView.loadUrl("https://$ASSET_HOST/")
        }
        updateStatusBadge()
    }

    private fun injectConfiguredServerOrigin(currentUrl: String?) {
        if (currentUrl == null || !currentUrl.startsWith("https://$ASSET_HOST/")) {
            return
        }
        val serverUrl = configuredServerUrl()
        val escaped = serverUrl
            .replace("\\", "\\\\")
            .replace("'", "\\'")
            .replace("\n", "")
            .replace("\r", "")
        val script = if (serverUrl.isNotBlank()) {
            "try{if(localStorage.getItem('pse_server_url_v1')!=='$escaped'){localStorage.setItem('pse_server_url_v1','$escaped');}}catch(e){}"
        } else {
            "try{localStorage.removeItem('pse_server_url_v1');}catch(e){}"
        }
        webView.evaluateJavascript(script, null)
    }

    private fun updateStatusBadge() {
        val serverUrl = configuredServerUrl()
        statusView.text = when {
            serverUrl.isBlank() -> getString(R.string.status_offline_shell)
            isDirectMode() -> getString(R.string.status_connected_direct, serverUrl)
            else -> getString(R.string.status_connected_shell, serverUrl)
        }
    }

    private fun showServerDialog() {
        val container = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(20), dp(12), dp(20), dp(4))
        }

        val help = TextView(this).apply {
            text = getString(R.string.dialog_server_help)
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 12f)
            setPadding(0, 0, 0, dp(8))
        }

        val input = EditText(this).apply {
            hint = "https://search.example.org or http://10.0.2.2:4173"
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_URI
            setText(configuredServerUrl())
            setSingleLine(true)
        }

        val directCheck = CheckBox(this).apply {
            text = getString(R.string.dialog_direct_mode)
            isChecked = isDirectMode()
        }

        container.addView(help)
        container.addView(input)
        container.addView(directCheck)

        AlertDialog.Builder(this)
            .setTitle(R.string.dialog_server_title)
            .setView(container)
            .setPositiveButton(R.string.btn_save) { _, _ ->
                val raw = input.text?.toString().orEmpty().trim()
                if (raw.isEmpty()) {
                    prefs.edit().remove(KEY_SERVER_URL).putBoolean(KEY_DIRECT_MODE, directCheck.isChecked).apply()
                    loadStartDestination()
                    return@setPositiveButton
                }
                val validated = validateServerUrl(raw)
                if (validated == null) {
                    Toast.makeText(this, R.string.err_invalid_server_url, Toast.LENGTH_LONG).show()
                    return@setPositiveButton
                }
                val isHttp = validated.startsWith("http://", ignoreCase = true)
                val host = runCatching { URI(validated).host.orEmpty() }.getOrDefault("")
                if (isHttp && host !in setOf("localhost", "127.0.0.1", "10.0.2.2")) {
                    Toast.makeText(this, R.string.warn_http_cleartext, Toast.LENGTH_LONG).show()
                }
                prefs.edit()
                    .putString(KEY_SERVER_URL, validated)
                    .putBoolean(KEY_DIRECT_MODE, directCheck.isChecked)
                    .apply()
                loadStartDestination()
            }
            .setNeutralButton(R.string.btn_clear_data) { _, _ ->
                webView.clearCache(true)
                WebStorage.getInstance().deleteAllData()
                Toast.makeText(this, R.string.msg_cache_cleared, Toast.LENGTH_SHORT).show()
            }
            .setNegativeButton(android.R.string.cancel, null)
            .show()
    }

    private fun validateServerUrl(raw: String): String? {
        return try {
            val uri = URI(raw)
            val scheme = uri.scheme?.lowercase(Locale.US) ?: return null
            if (scheme != "http" && scheme != "https") return null
            if (uri.host.isNullOrBlank()) return null
            if (!uri.userInfo.isNullOrBlank()) return null
            val portPart = if (uri.port != -1) ":${uri.port}" else ""
            val pathPart = uri.rawPath.orEmpty().trimEnd('/')
            "$scheme://${uri.host}$portPart$pathPart"
        } catch (_: Exception) {
            null
        }
    }

    private fun renderOfflineErrorPage(failingUrl: String, detail: String) {
        val safeUrl = TextUtils.htmlEncode(failingUrl)
        val safeDetail = TextUtils.htmlEncode(detail)
        val html = """
            <!doctype html>
            <html lang="en">
            <head>
              <meta charset="utf-8" />
              <meta name="viewport" content="width=device-width,initial-scale=1" />
              <style>
                body { font-family: system-ui, sans-serif; margin: 2rem 1.25rem; color: #0f172a; background: #f8fafc; }
                .card { max-width: 28rem; margin: auto; padding: 1.25rem; border-radius: 0.75rem; background: #fff; border: 1px solid #cbd5e1; }
                h1 { font-size: 1.1rem; margin: 0 0 0.5rem; }
                p { font-size: 0.9rem; color: #475569; word-break: break-word; }
              </style>
            </head>
            <body>
              <div class="card">
                <h1>Unable to reach server</h1>
                <p>$safeUrl</p>
                <p>$safeDetail</p>
                <p>Tap <strong>Server</strong> in the bar above to change your self-hosted URL, or tap <strong>Reload</strong> to retry.</p>
              </div>
            </body>
            </html>
        """.trimIndent()
        webView.loadDataWithBaseURL(null, html, "text/html", "utf-8", null)
    }

    private fun openExternally(uri: Uri) {
        try {
            val intent = Intent(Intent.ACTION_VIEW, uri).apply {
                addCategory(Intent.CATEGORY_BROWSABLE)
            }
            startActivity(intent)
        } catch (_: ActivityNotFoundException) {
            Toast.makeText(this, R.string.err_no_browser, Toast.LENGTH_SHORT).show()
        }
    }

    private fun registerBackHandler() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            val cb = OnBackInvokedCallback {
                if (webView.canGoBack()) {
                    webView.goBack()
                } else {
                    finish()
                }
            }
            backCallback = cb
            onBackInvokedDispatcher.registerOnBackInvokedCallback(
                OnBackInvokedDispatcher.PRIORITY_DEFAULT,
                cb,
            )
        }
    }

    @Deprecated("Deprecated in Java")
    override fun onBackPressed() {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU && webView.canGoBack()) {
            webView.goBack()
            return
        }
        @Suppress("DEPRECATION")
        super.onBackPressed()
    }

    override fun onSaveInstanceState(outState: Bundle) {
        super.onSaveInstanceState(outState)
        webView.saveState(outState)
    }

    override fun onDestroy() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            backCallback?.let { onBackInvokedDispatcher.unregisterOnBackInvokedCallback(it) }
        }
        webView.destroy()
        super.onDestroy()
    }

    private fun dp(value: Int): Int = TypedValue.applyDimension(
        TypedValue.COMPLEX_UNIT_DIP,
        value.toFloat(),
        resources.displayMetrics,
    ).toInt()

    companion object {
        private const val PREFS_NAME = "pse_android_prefs"
        private const val KEY_SERVER_URL = "server_url"
        private const val KEY_DIRECT_MODE = "direct_mode"
        private const val ASSET_HOST = "appassets.androidplatform.net"

        private val COLOR_BG_LIGHT = Color.parseColor("#F8FAFC")
        private val COLOR_BG_DARK = Color.parseColor("#0F172A")
        private val COLOR_SURFACE_LIGHT = Color.parseColor("#FFFFFF")
        private val COLOR_SURFACE_DARK = Color.parseColor("#1E293B")
        private val COLOR_TEXT_LIGHT = Color.parseColor("#0F172A")
        private val COLOR_TEXT_DARK = Color.parseColor("#F8FAFC")
        private val COLOR_MUTED_LIGHT = Color.parseColor("#475569")
        private val COLOR_MUTED_DARK = Color.parseColor("#94A3B8")
        private val COLOR_BTN_LIGHT = Color.parseColor("#E2E8F0")
        private val COLOR_BTN_DARK = Color.parseColor("#334155")
    }
}
