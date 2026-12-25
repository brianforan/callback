import { describe, expect, it } from 'vitest';

import { pasteFormat, readPastedSettings } from './scoutSettings';
import type { Scout, ScoutSettingsPayload } from './types';

const config = {
  limits: [
    {
      key: 'target_leads',
      label: 'Leads',
      help: '',
      unit: 'leads',
      minimum: 1,
      maximum: 100,
      default: 25,
      by_engine: { companies: { label: 'Leads', help: '', minimum: 1, maximum: 60, default: 25 } },
    },
    {
      key: 'max_minutes',
      label: 'Time limit',
      help: '',
      unit: 'minutes',
      minimum: 2,
      maximum: 20,
      default: 10,
    },
  ],
  posted_within_options: [7, 14, 30],
  description_max_length: 600,
  technology_names: ['Laravel', 'PostgreSQL', 'MuleSoft'],
  fact_sheet_skills: [],
} as unknown as Scout;

const current: ScoutSettingsPayload = {
  description: 'Backend work',
  title_families: [],
  work_modes: [],
  location: '',
  posted_within_days: null,
  fit_mode: 'balanced',
  engine: 'companies',
  agency_mode: 'include',
  relocation: 'none',
  must_have: [],
  rule_out: [],
  levels: [],
  limits: { target_leads: 25, max_minutes: 10 },
};

function read(value: unknown) {
  return readPastedSettings(JSON.stringify(value), current, config);
}

describe('pasted Scout settings', () => {
  it('lays the pasted keys over the form and keeps the rest', () => {
    const result = read({ must_have: ['Laravel'], levels: ['senior'], limits: { target_leads: 40 } });
    expect(result).toMatchObject({
      ok: true,
      changed: ['Must use', 'Levels', 'Leads'],
      ignored: [],
    });
    if (!result.ok) return;
    expect(result.settings.must_have).toEqual(['Laravel']);
    expect(result.settings.description).toBe('Backend work');
    expect(result.settings.limits).toEqual({ target_leads: 40, max_minutes: 10 });
  });

  it("uses the server's spelling of a known technology and drops repeats", () => {
    const result = read({ must_have: ['laravel', 'Laravel', ' postgresql ', 'Filament'] });
    expect(result.ok && result.settings.must_have).toEqual(['Laravel', 'PostgreSQL', 'Filament']);
  });

  it('reads JSON inside a Markdown code fence', () => {
    const text = '```json\n{"fit_mode": "wide"}\n```';
    const result = readPastedSettings(text, current, config);
    expect(result.ok && result.settings.fit_mode).toBe('wide');
  });

  it('names every value it refuses, and fills nothing', () => {
    const result = read({
      levels: ['senior', 'lead'],
      fit_mode: 'loose',
      must_have: null,
      posted_within_days: 10,
      limits: { target_leads: 61 },
      title_families: ['x'],
    });
    expect(result.ok).toBe(false);
    if (result.ok) return;
    expect(result.errors).toHaveLength(6);
    expect(result.errors.join(' ')).toContain('"lead"');
    expect(result.errors.join(' ')).toContain('Use [] for no stack rule');
    expect(result.errors.join(' ')).toContain('from 1 to 60');
  });

  it('refuses text longer than the form takes', () => {
    const result = read({ description: 'a'.repeat(601) });
    expect(result).toEqual({ ok: false, errors: ['description: 601 characters, at most 600.'] });
  });

  it('refuses more technologies or title phrases than the form takes', () => {
    const many = Array.from({ length: 16 }, (_, index) => `title ${index}`);
    const result = read({ must_have: many.slice(0, 13), title_families: many });
    expect(result.ok).toBe(false);
  });

  it('ignores the engine, and lists keys that are not settings', () => {
    const result = read({ engine: 'agent', work: 'Backend', limits: { credits: 3 } });
    expect(result).toMatchObject({ ok: true, changed: [], ignored: ['work', 'limits.credits'] });
  });

  it('keeps agency listings for the retired find-the-employer choice', () => {
    const result = read({ agency_mode: 'find_employer' });
    expect(result.ok && result.settings.agency_mode).toBe('include');
  });

  it('refuses a list, a bare value and broken JSON', () => {
    expect(read([{ fit_mode: 'wide' }]).ok).toBe(false);
    expect(read('wide').ok).toBe(false);
    expect(readPastedSettings('{"fit_mode": ', current, config).ok).toBe(false);
  });
});

describe('the format given to an assistant', () => {
  const format = pasteFormat(config);

  it('names every key, allowed value and range the paste checks', () => {
    for (const key of [
      'description',
      'must_have',
      'rule_out',
      'levels',
      'title_families',
      'work_modes',
      'location',
      'relocation',
      'posted_within_days',
      'fit_mode',
      'agency_mode',
      'limits',
    ]) {
      expect(format).toContain(`"${key}"`);
    }
    expect(format).toContain('"intern" | "junior" | "mid" | "senior" | "staff" | "principal" | "manager"');
    expect(format).toContain('7 | 14 | 30 | null');
    expect(format).toContain('"target_leads": whole number, 1 to 60');
    expect(format).toContain('at most 600 characters');
    expect(format).toContain('Laravel, PostgreSQL, MuleSoft');
  });

  it('says must_have is only preferred under a wide net', () => {
    expect(format).toContain('With "wide" they are only preferred');
    expect(format).toContain('It never loosens rule_out or levels.');
  });

  it('gives an example the paste accepts, with no technology for a model to copy', () => {
    const example = format.slice(format.indexOf('Example:') + 'Example:'.length);
    expect(JSON.parse(example)).toMatchObject({ must_have: [], rule_out: [] });
    expect(readPastedSettings(example, current, config).ok).toBe(true);
  });
});
