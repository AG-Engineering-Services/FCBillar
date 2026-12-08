package com.agenginyeria.fcbillar;

import android.app.Activity;
import android.content.SharedPreferences;
import android.net.Uri;
import android.os.Bundle;
import android.view.KeyEvent;
import android.view.View;
import android.view.ViewGroup;
import android.view.WindowManager;
import android.webkit.RenderProcessGoneDetail;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.FrameLayout;

import java.io.ByteArrayOutputStream;
import java.io.InputStream;

public class MainActivity extends Activity {

    private static final String OFFLINE_URL = "file:///android_asset/offline.html";

    // De quin club és l'app: surt de clubs/<club>/res/values/strings.xml.
    String host;
    String clubName;
    String clubId;

    private FrameLayout root;
    private WebView web;
    private String navScript;

    // Vídeo a pantalla completa (el botó de pantalla completa de YouTube o SOOP).
    private View fullView;
    private WebChromeClient.CustomViewCallback fullCallback;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);

        host = getString(R.string.club_host);
        clubName = getString(R.string.club_name);
        clubId = getString(R.string.club_id);
        navScript = readAsset("tvnav.js");
        root = new FrameLayout(this);
        root.setBackgroundColor(0xFF000000);
        setContentView(root);

        createWeb();
        if (savedInstanceState != null && web.restoreState(savedInstanceState) != null) return;
        web.loadUrl(lastUrl());
    }

    private void createWeb() {
        web = new WebView(this);
        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setDatabaseEnabled(true);
        s.setMediaPlaybackRequiresUserGesture(false);
        s.setUseWideViewPort(true);
        s.setLoadWithOverviewMode(true);
        // La pàgina de "sense connexió" és dins l'APK.
        s.setAllowFileAccess(true);

        web.setWebChromeClient(new TvChrome(this));
        web.setWebViewClient(new NavClient(this));

        // El comandament mou el focus entre enllaços i botons amb les fletxes.
        web.setFocusable(true);
        web.setFocusableInTouchMode(true);
        root.addView(web, new FrameLayout.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        web.requestFocus(View.FOCUS_DOWN);
    }

    // ---------- Navegació amb el comandament ----------

    /**
     * A la web del club, la navegació es carrega de la mateixa web
     * (/tv/tvnav.js): així les millores arriben a la tele amb cada desplegament,
     * sense reinstal·lar l'APK. Si no es pot baixar, té un error o triga més de
     * 5 s, es fa servir la còpia que porta l'APK.
     */
    String loaderScript() {
        return "(function(){"
            + "if(window.__tvnav||window.__tvnavLoading)return;"
            + "window.__tvnavLoading=true;"
            + "function bundled(){if(window.__tvnav)return;" + navScript + "\n}"
            + "var s=document.createElement('script');"
            + "s.src='/tv/tvnav.js';"
            + "s.onload=function(){setTimeout(bundled,0);};"
            + "s.onerror=bundled;"
            + "setTimeout(bundled,5000);"
            + "(document.head||document.documentElement).appendChild(s);"
            + "})();";
    }

    // ---------- Tornar on era ----------

    private SharedPreferences prefs() {
        return getSharedPreferences("tv", MODE_PRIVATE);
    }

    /** L'última pàgina de la web que es va obrir; si no n'hi ha, l'inici. */
    private String lastUrl() {
        String url = prefs().getString("last_url", null);
        return url != null ? url : "https://" + host + "/";
    }

    void rememberUrl(String url) {
        if (url == null) return;
        Uri u = Uri.parse(url);
        if ("https".equals(u.getScheme()) && host.equals(u.getHost())) {
            prefs().edit().putString("last_url", url).apply();
        }
    }

    // ---------- Sense connexió ----------

    void showOffline(String failedUrl) {
        String back = failedUrl != null && failedUrl.startsWith("https://") ? failedUrl : lastUrl();
        web.loadUrl(OFFLINE_URL + "?club=" + Uri.encode(clubName) + "#" + Uri.encode(back));
    }

    // ---------- El motor de la web s'ha tancat ----------

    /**
     * Amb molts vídeos alhora, Android pot tancar el procés que dibuixa la web
     * per falta de memòria. Si no es fa res, l'app sencera es tanca: aquí es
     * crea una WebView nova i es torna a la mateixa pàgina.
     */
    void recoverFromCrash(WebView dead) {
        String url = dead.getUrl();
        hideFullscreen();
        root.removeView(dead);
        dead.destroy();
        createWeb();
        web.loadUrl(url != null && url.startsWith("https://") ? url : lastUrl());
    }

    /** Injecta la navegació amb fletxes, recorda la pàgina i gestiona errors. */
    private static class NavClient extends WebViewClient {
        private final MainActivity activity;

        NavClient(MainActivity activity) {
            this.activity = activity;
        }

        @Override
        public WebResourceResponse shouldInterceptRequest(WebView view, WebResourceRequest req) {
            if (SoopQuality.handles(req.getUrl(), req.getMethod())) {
                return SoopQuality.fetch(req.getUrl().toString(), req.getRequestHeaders());
            }
            return null;
        }

        @Override
        public void onPageFinished(WebView view, String url) {
            Uri u = url == null ? null : Uri.parse(url);
            boolean club = u != null && "https".equals(u.getScheme()) && activity.host.equals(u.getHost());
            view.evaluateJavascript(club ? activity.loaderScript() : activity.navScript, null);
            activity.rememberUrl(url);
        }

        @Override
        public void onReceivedError(WebView view, WebResourceRequest req, WebResourceError error) {
            // Només si falla la pàgina sencera, no una imatge o un vídeo.
            if (req.isForMainFrame()) activity.showOffline(req.getUrl().toString());
        }

        @Override
        public boolean onRenderProcessGone(WebView view, RenderProcessGoneDetail detail) {
            activity.recoverFromCrash(view);
            return true;
        }
    }

    // ---------- Vídeo a pantalla completa ----------

    private static class TvChrome extends WebChromeClient {
        private final MainActivity activity;

        TvChrome(MainActivity activity) {
            this.activity = activity;
        }

        @Override
        public void onShowCustomView(View view, CustomViewCallback callback) {
            activity.showFullscreen(view, callback);
        }

        @Override
        public void onHideCustomView() {
            activity.hideFullscreen();
        }
    }

    void showFullscreen(View view, WebChromeClient.CustomViewCallback callback) {
        if (fullView != null) {
            callback.onCustomViewHidden();
            return;
        }
        fullView = view;
        fullCallback = callback;
        root.addView(view, new FrameLayout.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        web.setVisibility(View.GONE);
        view.requestFocus();
    }

    void hideFullscreen() {
        if (fullView == null) return;
        root.removeView(fullView);
        fullView = null;
        if (web != null) {
            web.setVisibility(View.VISIBLE);
            web.requestFocus();
        }
        WebChromeClient.CustomViewCallback cb = fullCallback;
        fullCallback = null;
        if (cb != null) cb.onCustomViewHidden();
    }

    // ---------- Botó Enrere ----------

    /** Si la web no ha gestionat el botó Enrere, torna enrere o surt. */
    // Sense <String>: el d8 de build-tools 34 falla amb la signatura genèrica
    // que genera el javac de JDK 21.
    @SuppressWarnings({"rawtypes", "unchecked"})
    private static class BackCallback implements ValueCallback {
        private final MainActivity activity;

        BackCallback(MainActivity activity) {
            this.activity = activity;
        }

        @Override
        public void onReceiveValue(Object result) {
            if ("\"true\"".equals(result)) return;
            WebView web = activity.web;
            // La pàgina de "sense connexió" no és una pàgina on tornar.
            if (web.canGoBack() && !OFFLINE_URL.equals(stripHash(web.getUrl()))) web.goBack();
            else activity.finish();
        }
    }

    static String stripHash(String url) {
        if (url == null) return null;
        int i = url.indexOf('#');
        return i < 0 ? url : url.substring(0, i);
    }

    @Override
    public boolean onKeyDown(int keyCode, KeyEvent event) {
        // El botó Enrere del comandament, per ordre: surt del vídeo a pantalla
        // completa; tanca el mosaic de Billar en directe o el menú obert; torna
        // a la pàgina anterior; i si no n'hi ha, surt de l'app.
        if (keyCode == KeyEvent.KEYCODE_BACK) {
            if (fullView != null) {
                hideFullscreen();
                return true;
            }
            web.evaluateJavascript(
                "(window.__tvnav && window.__tvnav.back) ? String(window.__tvnav.back()) : 'false'",
                new BackCallback(this));
            return true;
        }
        return super.onKeyDown(keyCode, event);
    }

    private String readAsset(String name) {
        try (InputStream in = getAssets().open(name)) {
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            byte[] buf = new byte[8192];
            int n;
            while ((n = in.read(buf)) > 0) out.write(buf, 0, n);
            return out.toString("UTF-8");
        } catch (Exception e) {
            return "";
        }
    }

    @Override
    protected void onSaveInstanceState(Bundle out) {
        super.onSaveInstanceState(out);
        web.saveState(out);
    }

    // En segon pla (s'ha premut Inici) s'aturen els temporitzadors de la web:
    // ningú no la mira i la Mi Box té el processador just.
    @Override
    protected void onPause() {
        web.onPause();
        web.pauseTimers();
        super.onPause();
    }

    @Override
    protected void onResume() {
        super.onResume();
        web.resumeTimers();
        web.onResume();
        Updater.onResume(this);
    }

    @Override
    protected void onDestroy() {
        if (web != null) {
            root.removeView(web);
            web.destroy();
        }
        super.onDestroy();
    }
}
