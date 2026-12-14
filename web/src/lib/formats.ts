/**
 * Mitjana (caramboles/entrades) amb tres decimals, com als PDF de la federació.
 * Les pàgines d'un campionat i d'un open la mostraven amb 4 i 3 decimals
 * respectivament: la mateixa mitjana sortia diferent segons d'on s'hi arribés.
 */
export function mitjana3(v: number | null | undefined): string {
	return v == null ? '—' : v.toFixed(3);
}
