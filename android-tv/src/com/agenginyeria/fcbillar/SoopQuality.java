package com.agenginyeria.fcbillar;

import android.webkit.CookieManager;
import android.webkit.WebResourceResponse;

import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.util.Iterator;
import java.util.List;
import java.util.Map;

/**
 * Baixa la pàgina del reproductor de SOOP i hi afegeix, abans de res, la
 * qualitat de vídeo. Sense això el reproductor baixa l'original (1920x1080)
 * i amb uns quants al mosaic la Mi Box no dona l'abast. El reproductor llegeix
 * la qualitat de localStorage ("quality"): LOW 640x360, NORMAL 960x540,
 * HIGH 1280x720, ORIGINAL 1920x1080.
 *
 * Els tipus genèrics (Map, List) van sense paràmetres a propòsit: el d8 de
 * build-tools 34 falla amb les signatures genèriques que genera el javac de
 * JDK 21.
 */
final class SoopQuality {

    // Mida real del reproductor, en píxels de pantalla: una casella del mosaic
    // fa menys de 1280 i va a 540p; un sol vídeo a pantalla completa, a 720p.
    private static final String SCRIPT =
        "<script>(function(){try{" +
        "var w=(window.innerWidth||0)*(window.devicePixelRatio||1);" +
        "localStorage.setItem('quality',w<1280?'NORMAL':'HIGH');" +
        "}catch(e){}})();</script>";

    private SoopQuality() {}

    static boolean handles(android.net.Uri url, String method) {
        String path = url.getPath();
        return "GET".equals(method) && "play.sooplive.com".equals(url.getHost())
            && path != null && path.endsWith("/embed");
    }

    /** La pàgina amb la qualitat afegida, o null si no s'ha pogut baixar (es carrega com sempre). */
    @SuppressWarnings("rawtypes")
    static WebResourceResponse fetch(String url, Map requestHeaders) {
        HttpURLConnection c = null;
        try {
            c = (HttpURLConnection) new URL(url).openConnection();
            c.setConnectTimeout(10000);
            c.setReadTimeout(15000);
            c.setInstanceFollowRedirects(true);
            if (requestHeaders != null) {
                for (Iterator it = requestHeaders.entrySet().iterator(); it.hasNext(); ) {
                    Map.Entry e = (Map.Entry) it.next();
                    if (e.getKey() != null && e.getValue() != null) {
                        c.setRequestProperty(e.getKey().toString(), e.getValue().toString());
                    }
                }
            }
            CookieManager cookies = CookieManager.getInstance();
            String cookie = cookies.getCookie(url);
            if (cookie != null) c.setRequestProperty("Cookie", cookie);

            if (c.getResponseCode() != 200) return null;

            List setCookies = (List) c.getHeaderFields().get("Set-Cookie");
            if (setCookies != null) {
                for (Object v : setCookies) cookies.setCookie(url, v.toString());
            }

            ByteArrayOutputStream buf = new ByteArrayOutputStream();
            InputStream in = c.getInputStream();
            try {
                byte[] b = new byte[16384];
                int n;
                while ((n = in.read(b)) > 0) buf.write(b, 0, n);
            } finally {
                in.close();
            }
            String html = buf.toString("UTF-8");

            int head = html.indexOf("<head");
            int at = head < 0 ? -1 : html.indexOf('>', head) + 1;
            if (at <= 0) return null;
            html = html.substring(0, at) + SCRIPT + html.substring(at);

            return new WebResourceResponse("text/html", "UTF-8",
                new ByteArrayInputStream(html.getBytes("UTF-8")));
        } catch (Exception e) {
            return null;
        } finally {
            if (c != null) c.disconnect();
        }
    }
}
