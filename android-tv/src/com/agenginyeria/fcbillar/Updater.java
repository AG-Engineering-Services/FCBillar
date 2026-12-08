package com.agenginyeria.fcbillar;

import android.app.AlertDialog;
import android.app.PendingIntent;
import android.content.ActivityNotFoundException;
import android.content.Context;
import android.content.DialogInterface;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageInstaller;
import android.net.Uri;
import android.os.Build;
import android.provider.Settings;
import android.widget.Toast;

import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;

/**
 * L'app es posa al dia sola: la web del club publica a /tv/version.json quina
 * és l'última versió i on és l'APK. Si n'hi ha una de nova, l'app ho pregunta
 * un cop i, si es diu que sí, la baixa i la instal·la per sobre.
 *
 * Android només accepta l'APK nova si està signada amb la mateixa clau que la
 * instal·lada, així que una APK d'una altra procedència no hi pot entrar.
 */
final class Updater {

    private static final String INFO_URL = "https://cbmonforte.vercel.app/tv/version.json";
    private static final String HOST = "cbmonforte.vercel.app";
    // Com a molt, una consulta cada 6 hores; i si es diu «Ara no», fins demà.
    private static final long CHECK_EVERY = 6L * 60 * 60 * 1000;
    private static final long SNOOZE = 24L * 60 * 60 * 1000;

    // L'APK que s'estava a punt d'instal·lar quan s'ha hagut d'anar a
    // Configuració a donar permís: en tornar a l'app, s'instal·la.
    private static String pendingApk;

    private Updater() {}

    /** Es crida cada cop que l'app passa a primer pla. */
    static void onResume(MainActivity a) {
        if (pendingApk != null && canInstall(a)) {
            String apk = pendingApk;
            pendingApk = null;
            download(a, apk);
            return;
        }
        SharedPreferences p = a.getSharedPreferences("tv", Context.MODE_PRIVATE);
        long now = System.currentTimeMillis();
        if (now < p.getLong("update_snoozed_until", 0)) return;
        if (now - p.getLong("update_checked", 0) < CHECK_EVERY) return;
        p.edit().putLong("update_checked", now).apply();
        new Thread(new Check(a)).start();
    }

    private static int installedVersion(Context c) {
        try {
            return c.getPackageManager().getPackageInfo(c.getPackageName(), 0).versionCode;
        } catch (Exception e) {
            return Integer.MAX_VALUE;  // si no se sap, no s'ofereix res
        }
    }

    private static boolean canInstall(Context c) {
        return Build.VERSION.SDK_INT < 26 || c.getPackageManager().canRequestPackageInstalls();
    }

    private static HttpURLConnection open(String url) throws Exception {
        HttpURLConnection c = (HttpURLConnection) new URL(url).openConnection();
        c.setConnectTimeout(15000);
        c.setReadTimeout(30000);
        c.setUseCaches(false);
        return c;
    }

    // ---------- Hi ha versió nova? ----------

    private static class Check implements Runnable {
        private final MainActivity activity;

        Check(MainActivity activity) {
            this.activity = activity;
        }

        @Override
        public void run() {
            try {
                HttpURLConnection c = open(INFO_URL);
                if (c.getResponseCode() != 200) return;
                ByteArrayOutputStream body = new ByteArrayOutputStream();
                InputStream in = c.getInputStream();
                byte[] buf = new byte[4096];
                int n;
                while ((n = in.read(buf)) > 0 && body.size() < 16384) body.write(buf, 0, n);
                in.close();
                JSONObject info = new JSONObject(body.toString("UTF-8"));
                int latest = info.getInt("versionCode");
                if (latest <= installedVersion(activity)) return;
                // Només APK de la mateixa web, i per https.
                URL apk = new URL(new URL(INFO_URL), info.getString("apk"));
                if (!"https".equals(apk.getProtocol()) || !HOST.equals(apk.getHost())) return;
                activity.runOnUiThread(new Offer(activity, info.optString("versionName", ""),
                    apk.toString()));
            } catch (Exception e) {
                // Sense xarxa o resposta estranya: ja es tornarà a mirar.
            }
        }
    }

    // ---------- La pregunta ----------

    private static class Offer implements Runnable, DialogInterface.OnClickListener {
        private final MainActivity activity;
        private final String version;
        private final String apk;

        Offer(MainActivity activity, String version, String apk) {
            this.activity = activity;
            this.version = version;
            this.apk = apk;
        }

        @Override
        public void run() {
            if (activity.isFinishing()) return;
            String which = version.isEmpty() ? "una versió nova" : "la versió " + version;
            new AlertDialog.Builder(activity, android.R.style.Theme_DeviceDefault_Dialog_Alert)
                .setTitle("Hi ha una versió nova de l'app")
                .setMessage("Ja es pot instal·lar " + which + " de l'app del Club Billar "
                    + "Monforte. Mentre s'instal·la, l'app es tancarà un moment.")
                .setPositiveButton("Instal·la-la", this)
                .setNegativeButton("Ara no", this)
                .show()
                .getButton(DialogInterface.BUTTON_POSITIVE).requestFocus();
        }

        @Override
        public void onClick(DialogInterface dialog, int button) {
            if (button == DialogInterface.BUTTON_POSITIVE) {
                install(activity, apk);
            } else {
                activity.getSharedPreferences("tv", Context.MODE_PRIVATE).edit()
                    .putLong("update_snoozed_until", System.currentTimeMillis() + SNOOZE).apply();
            }
        }
    }

    // ---------- Baixar i instal·lar ----------

    private static void install(MainActivity a, String apk) {
        if (canInstall(a)) {
            download(a, apk);
            return;
        }
        // Android 8 o més: la primera vegada cal permetre que aquesta app
        // instal·li apps. En tornar de Configuració, onResume() continua.
        pendingApk = apk;
        Toast.makeText(a, "Activa el permís per a CB Monforte i torna enrere.",
            Toast.LENGTH_LONG).show();
        try {
            a.startActivity(new Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                Uri.parse("package:" + a.getPackageName())));
        } catch (ActivityNotFoundException e) {
            try {
                a.startActivity(new Intent(Settings.ACTION_SECURITY_SETTINGS));
            } catch (ActivityNotFoundException e2) {
                // Sense pantalla de permisos: es prova igualment i Android dirà què cal.
                pendingApk = null;
                download(a, apk);
            }
        }
    }

    private static void download(MainActivity a, String apk) {
        Toast.makeText(a, "Baixant la versió nova…", Toast.LENGTH_SHORT).show();
        new Thread(new Download(a, apk)).start();
    }

    private static class Download implements Runnable {
        private final MainActivity activity;
        private final String apk;

        Download(MainActivity activity, String apk) {
            this.activity = activity;
            this.apk = apk;
        }

        @Override
        public void run() {
            PackageInstaller.Session session = null;
            try {
                HttpURLConnection c = open(apk);
                if (c.getResponseCode() != 200) throw new Exception("HTTP " + c.getResponseCode());
                PackageInstaller installer = activity.getPackageManager().getPackageInstaller();
                PackageInstaller.SessionParams params =
                    new PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL);
                params.setAppPackageName(activity.getPackageName());
                int id = installer.createSession(params);
                session = installer.openSession(id);
                InputStream in = c.getInputStream();
                OutputStream out = session.openWrite("app.apk", 0, -1);
                byte[] buf = new byte[65536];
                int n;
                while ((n = in.read(buf)) > 0) out.write(buf, 0, n);
                session.fsync(out);
                out.close();
                in.close();

                Intent done = new Intent(activity, InstallResult.class);
                // A partir d'Android 12 cal dir si el PendingIntent és modificable:
                // ho ha de ser, perquè l'instal·lador hi afegeix el resultat.
                int flags = PendingIntent.FLAG_UPDATE_CURRENT
                    | (Build.VERSION.SDK_INT >= 31 ? PendingIntent.FLAG_MUTABLE : 0);
                PendingIntent pi = PendingIntent.getBroadcast(activity, id, done, flags);
                session.commit(pi.getIntentSender());
                session.close();
            } catch (Exception e) {
                if (session != null) session.abandon();
                activity.runOnUiThread(new Notice(activity,
                    "No s'ha pogut baixar la versió nova. Es tornarà a provar més tard."));
            }
        }
    }

    static class Notice implements Runnable {
        private final Context context;
        private final String text;

        Notice(Context context, String text) {
            this.context = context;
            this.text = text;
        }

        @Override
        public void run() {
            Toast.makeText(context, text, Toast.LENGTH_LONG).show();
        }
    }
}
