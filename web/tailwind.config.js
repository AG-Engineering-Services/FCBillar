/* Vesteix Tailwind amb els tokens d'AGenginyeria, amb la identitat pròpia de
 * Resultats Billar a sobre (DESIGN.md i `src/lib/styles/fcb-tokens.css`): drap,
 * bola groga i bola vermella.
 *
 * El marcatge de l'aplicació fa servir les rampes de Tailwind de la manera
 * habitual —`text-emerald-700 dark:text-emerald-400`—, o sigui que la manera de
 * portar tota l'aplicació al sistema de casa d'una tirada és redefinir les
 * rampes, no reescriure 1.600 classes. Dins de cada rampa:
 *
 *   50-200    fons suaus del mode clar
 *   300-400   tinta del mode fosc      (on viuen les variants `dark:`)
 *   500-700   tinta i acció del mode clar
 *   800-950   fons del mode fosc i tintes pregones
 *
 * Els valors surten de `src/lib/styles/ag-tokens.css` (còpia dels estàndards,
 * `scripts/sync_tokens_ag.py`) i, on FCBillar en té de propis, de
 * `fcb-tokens.css`. Aquí es repeteixen perquè Tailwind compila a hex i no pot
 * llegir una variable CSS en temps de build.
 *
 * La paleta és més curta que la de Tailwind a posta: quan un pas no existeix a
 * casa nostra s'apunta al més proper que sí que hi és, en comptes d'inventar-ne
 * un de nou. El resultat és una aplicació més silenciosa, que és el que busca
 * el sistema: si no és una acció, no porta accent.
 */

/** Neutres: betum. Cap gris pur — tots amb biaix verd-terrós. */
const bitum = {
	// 50-300: el fons gris clar de Resultats Billar (DESIGN.md), on les
	// targetes blanques destaquen.
	50: '#F2F3F0',
	100: '#E7E9E5',
	200: '#D5D9D3',
	300: '#B8BEB9',
	// 400 i 500 són més foscos/clars que als tokens: 400 és tinta del fosc i
	// ha d'aguantar 4,5:1 sobre slate-700; 500 és la tinta secundària del clar i
	// ha d'aguantar 4,5:1 sobre els fons tenyits (slate-100, blue-50, amber-50).
	400: '#A0A7A1',
	500: '#5E655F',
	600: '#4E544F',
	700: '#333833',
	800: '#212523',
	900: '#161917',
	950: '#101211'
};

/** Accent d'acció: el verd del drap (DESIGN.md). L'únic color d'acció. */
const accent = {
	50: '#EEF5F0',
	100: '#DCEBE1',
	200: '#A9CDB6',
	300: '#7FD0A6',
	400: '#5FBF8F',
	// El xip actiu del fosc és `dark:bg-sky-500 dark:text-slate-900`.
	500: '#5FBF8F',
	600: '#0F5C3A',
	700: '#0A4229',
	800: '#08321F',
	900: '#062818',
	950: '#10241A'
};

/** Estat «bo». També és el verd de la sèrie 1 dels gràfics. */
const bo = {
	50: '#DCEFE4',
	100: '#DCEFE4',
	200: '#A6DCBE',
	300: '#4FC088',
	400: '#2FA96C',
	// Un pas més foscos que als tokens: 500 porta text blanc (4,78:1) i 600 és
	// tinta sobre emerald-50 (5,39:1).
	500: '#17834F',
	600: '#126C42',
	700: '#0E5533',
	800: '#0A3F26',
	900: '#0A3F26',
	950: '#12261B'
};

/** Estat «avís». */
const avis = {
	// 50-100 són la bola groga: el fons que marca el club i els seguits.
	50: '#F8F0D2',
	100: '#F6EBC4',
	200: '#EBD5A6',
	300: '#D2A050',
	400: '#B8811F',
	// L'ambre dels tokens (#C08018) és un color de marca, no de text: feia
	// 3,31:1 sobre blanc. Aquí 500-600 ja són tinta (4,68:1 sobre slate-100) i
	// 700 aguanta sobre amber-100 i amber-200.
	500: '#8F5D00',
	600: '#8F5D00',
	700: '#7A4F00',
	800: '#7A5000',
	900: '#7A5000',
	950: '#3A3220'
};

/** Estats «greu» i «crític». El vermell de l'escut de la FCB viu a part: és
 *  marca d'identitat, no un estat ni una acció. */
const greu = {
	50: '#F7E4DE',
	100: '#F7E4DE',
	200: '#DFA08E',
	// 300-400 són tinta del fosc: més clars que als tokens perquè aguantin
	// 4,5:1 sobre slate-800.
	300: '#F3A39C',
	400: '#F0857D',
	// La bola vermella: només estat (en directe, error, derrota).
	500: '#B3261E',
	600: '#B3261E',
	700: '#9A1F18',
	800: '#7C1A10',
	900: '#7C1A10',
	950: '#2B1A15'
};

/** Sèrie 5 dels gràfics. Aquí hi cauen els indigos i violetes del marcatge. */
const cat5 = {
	50: '#EFEAF6',
	100: '#E3DBF0',
	200: '#C9BCE0',
	300: '#BEA6DE',
	400: '#A485CC',
	500: '#7A4FA8',
	600: '#7A4FA8',
	700: '#5E3B83',
	800: '#452B60',
	900: '#452B60',
	950: '#1F1630'
};

/** @type {import('tailwindcss').Config} */
export default {
	// Tres estats, com mana el sistema: elecció explícita a `data-theme`, i si no
	// n'hi ha, la del sistema. La classe `dark` la posa el script d'app.html
	// abans del primer pintat perquè no hi hagi flaix.
	darkMode: 'class',
	content: ['./src/**/*.{html,js,svelte,ts}'],
	theme: {
		extend: {
			fontFamily: {
				// La sans del sistema: més estreta que Verdana, i a una taula de deu
				// columnes al mòbil això és el que compta. Els títols, la mateixa
				// en pes 800.
				sans: ['system-ui', 'Segoe UI', 'Roboto', 'Helvetica Neue', 'Arial', 'sans-serif'],
				// `font-mono` és a 143 llocs i gairebé sempre marca una xifra: ara és
				// la sans amb xifres tabulars (app.css). Per a un codi, `font-codi`.
				mono: ['system-ui', 'Segoe UI', 'Roboto', 'Helvetica Neue', 'Arial', 'sans-serif'],
				codi: ['Consolas', 'Cascadia Mono', 'DejaVu Sans Mono', 'monospace']
			},
			fontSize: {
				// Base de 15px: és una eina de consulta densa.
				base: ['0.9375rem', { lineHeight: '1.5' }],
				// El pas més petit del web (11px amb la base de 15px): les etiquetes de
				// 8 a 10px escrites a mà no es llegien.
				'2xs': ['0.7334rem', { lineHeight: '1rem' }]
			},
			borderRadius: {
				// Targetes de 8px i controls de 4-6px: l'aspecte d'app de resultats.
				// Tota la web ja fa servir `rounded-xl` a les targetes i `rounded-lg`
				// als controls; aquí només es decideix quant.
				none: '0',
				sm: '3px',
				DEFAULT: '4px',
				md: '6px',
				lg: '6px',
				xl: '8px',
				'2xl': '8px',
				'3xl': '8px',
				full: '9999px' // només per a punts i pastilles rodones de debò
			},
			boxShadow: {
				// Cap ombra. Si cal separar plans, un filet.
				none: 'none',
				sm: 'none',
				DEFAULT: 'none',
				md: 'none',
				lg: 'none',
				xl: 'none',
				'2xl': 'none',
				inner: 'none'
			},
			colors: {
				slate: bitum,
				gray: bitum,
				zinc: bitum,
				neutral: bitum,
				stone: bitum,
				sky: accent,
				blue: accent,
				cyan: accent,
				teal: bo,
				emerald: bo,
				green: bo,
				lime: bo,
				amber: avis,
				yellow: avis,
				orange: avis,
				red: greu,
				rose: greu,
				indigo: cat5,
				violet: cat5,
				purple: cat5,
				fuchsia: cat5,
				pink: cat5,
				// Marca d'identitat de la federació. NO és un accent: no es fa
				// servir per a accions, només per al filet de capçalera i el
				// distintiu. L'escut, quan hi sigui, va tal com és.
				fcb: '#E41824'
			}
		}
	},
	plugins: [require('@tailwindcss/forms')]
};
