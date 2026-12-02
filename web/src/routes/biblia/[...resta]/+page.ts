import { redirect } from '@sveltejs/kit';

// La Bíblia s'ha tret de la secció; els enllaços antics porten als sistemes.
export function load() {
	redirect(308, '/sistemes');
}
