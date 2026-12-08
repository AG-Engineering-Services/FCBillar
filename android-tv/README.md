# Apps dels clubs per a Android TV

Apps per veure la web d'un club a la tele amb el comandament. El codi és un de
sol, i cada club en té la seva app (`clubs/<club>/`):

| Club     | App         | Paquet                        | Web                   |
| -------- | ----------- | ----------------------------- | --------------------- |
| Monforte | CB Monforte | `com.agenginyeria.cbmonforte` | cbmonforte.vercel.app |
| Banyoles | CB Banyoles | `com.agenginyeria.cbbanyoles` | cbbanyoles.vercel.app |

Cada carpeta de club té el paquet (`package`), el nom, la web
(`res/values/strings.xml`), la icona i la imatge del menú de la tele.

La primera vegada s'instal·la a mà (per exemple, amb Send Files to TV). A
partir de la versió 2.2, l'app es posa al dia sola.

## Què s'actualitza sol

- **La navegació amb el comandament** (`tvnav.js`) es baixa de la web cada cop
  que s'obre una pàgina: CBBanyoles `static/tv/tvnav.js`. Un canvi aquí arriba a
  la tele amb el desplegament de la web, sense APK nova. L'APK en porta una còpia
  a `assets/tvnav.js` per si no la pot baixar.
- **L'app mateixa** (el codi Java): en passar a primer pla, com a molt un cop
  cada 6 hores, l'app llegeix `https://<web del club>/tv/<club>/version.json`. Si
  hi ha un `versionCode` més alt que l'instal·lat, pregunta si es vol
  instal·lar i baixa l'APK de la mateixa web.

## Publicar una versió nova

1. Puja `android:versionCode` i `android:versionName` a `AndroidManifest.xml`.
2. Copia `static/tv/tvnav.js` de CBBanyoles a `assets/tvnav.js`.
3. Construeix la de cada club, sempre amb la mateixa clau (`cbmonforte-tv.jks`,
   que no és al repositori; serveix per a tots els clubs). Amb una altra clau,
   Android no deixa instal·lar-la per sobre:

   ```bash
   ANDROID_HOME=/camí/al/sdk KEYSTORE=/camí/a/cbmonforte-tv.jks ./build.sh monforte
   ANDROID_HOME=/camí/al/sdk KEYSTORE=/camí/a/cbmonforte-tv.jks ./build.sh banyoles
   ```

4. A CBBanyoles, copia `build/cb<club>-tv.apk` a `static/tv/<club>/` i posa el
   mateix `versionCode` i `versionName` a `static/tv/<club>/version.json`. Puja
   els dos fitxers en el mateix commit: si `version.json` anés per davant, l'app
   oferiria una versió que encara no és a la web.
