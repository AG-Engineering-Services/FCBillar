package com.agenginyeria.fcbillar;

import android.app.Activity;
import android.os.Bundle;
import android.view.KeyEvent;
import android.view.View;
import android.view.WindowManager;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;

import java.io.ByteArrayOutputStream;
import java.io.InputStream;

public class MainActivity extends Activity {

    private static final String START_URL = "https://cbmonforte.vercel.app/";

    private WebView web;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);

        web = new WebView(this);
        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setDatabaseEnabled(true);
        s.setMediaPlaybackRequiresUserGesture(false);
        s.setUseWideViewPort(true);
        s.setLoadWithOverviewMode(true);

        web.setWebChromeClient(new WebChromeClient());
        web.setWebViewClient(new NavClient(readAsset("tvnav.js")));

        // El comandament mou el focus entre enllaços i botons amb les fletxes.
        web.setFocusable(true);
        web.setFocusableInTouchMode(true);
        web.requestFocus(View.FOCUS_DOWN);

        setContentView(web);

        if (savedInstanceState != null) {
            web.restoreState(savedInstanceState);
        } else {
            web.loadUrl(START_URL);
        }
    }

    /** Injecta la navegació amb fletxes a cada pàgina que es carrega. */
    private static class NavClient extends WebViewClient {
        private final String script;

        NavClient(String script) {
            this.script = script;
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
            view.evaluateJavascript(script, null);
        }
    }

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
            if (activity.web.canGoBack()) activity.web.goBack();
            else activity.finish();
        }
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

    @Override
    public boolean onKeyDown(int keyCode, KeyEvent event) {
        // El botó Enrere del comandament: primer tanca el mosaic de Billar en
        // directe si és obert; si no, torna a la pàgina anterior, i si no n'hi
        // ha, surt de l'app.
        if (keyCode == KeyEvent.KEYCODE_BACK) {
            web.evaluateJavascript(
                "(window.__tvnav && window.__tvnav.back) ? String(window.__tvnav.back()) : 'false'",
                new BackCallback(this));
            return true;
        }
        return super.onKeyDown(keyCode, event);
    }

    @Override
    protected void onPause() {
        web.onPause();
        super.onPause();
    }

    @Override
    protected void onResume() {
        super.onResume();
        web.onResume();
    }
}
