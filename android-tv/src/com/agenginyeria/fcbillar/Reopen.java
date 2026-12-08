package com.agenginyeria.fcbillar;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;

/**
 * Després d'actualitzar-se, Android tanca l'app: aquí es torna a obrir sola.
 * Fins a Android 9 (la Mi Box) funciona; a les versions més noves Android no
 * deixa obrir pantalles des de segon pla i cal obrir-la a mà.
 */
public class Reopen extends BroadcastReceiver {

    @Override
    public void onReceive(Context context, Intent intent) {
        if (!Intent.ACTION_MY_PACKAGE_REPLACED.equals(intent.getAction())) return;
        try {
            Intent open = new Intent(context, MainActivity.class);
            open.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            context.startActivity(open);
        } catch (Exception e) {
            // Android no ho permet: es queda tancada fins que s'obri.
        }
    }
}
