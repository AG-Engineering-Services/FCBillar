import { describe, expect, it } from 'vitest';
import { mitjana3 } from './formats';

describe('mitjana3', () => {
	it('escriu tres decimals', () => {
		expect(mitjana3(1.19444)).toBe('1.194');
		expect(mitjana3(1.2)).toBe('1.200');
	});
	it('sense mitjana, un guió', () => {
		expect(mitjana3(null)).toBe('—');
		expect(mitjana3(undefined)).toBe('—');
	});
});
