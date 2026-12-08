package com.agenginyeria.fcbillar;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageInstaller;
import android.widget.Toast;

/**
 * Resposta de l'instal·lador d'Android a l'actualització: o demana confirmació
 * (la pantalla d'«Instal·lar» del sistema) o diu que ha fallat.
 */
public class InstallResult extends BroadcastReceiver {

    @Override
    public void onReceive(Context context, Intent intent) {
        int status = intent.getIntExtra(PackageInstaller.EXTRA_STATUS, PackageInstaller.STATUS_FAILURE);
        if (status == PackageInstaller.STATUS_PENDING_USER_ACTION) {
            Intent confirm = (Intent) intent.getParcelableExtra(Intent.EXTRA_INTENT);
            if (confirm == null) return;
            confirm.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            try {
                context.startActivity(confirm);
            } catch (Exception e) {
                Toast.makeText(context, "No s'ha pogut obrir l'instal·lador.", Toast.LENGTH_LONG).show();
            }
        } else if (status != PackageInstaller.STATUS_SUCCESS) {
            // Si l'usuari ha dit que no a la pantalla del sistema, no cal avisar.
            if (status == PackageInstaller.STATUS_FAILURE_ABORTED) return;
            Toast.makeText(context, "No s'ha pogut instal·lar la versió nova.", Toast.LENGTH_LONG).show();
        }
    }
}
