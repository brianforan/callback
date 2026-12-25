import { LEVELS } from './postings';
import type {
  AgencyMode,
  FitMode,
  PostingLevel,
  Relocation,
  Scout,
  ScoutLimitRange,
  ScoutSettingsPayload,
  WorkMode,
} from './types';

// Match the server's limits (app/scout/limits.py and app/scout/match.py).
export const LOCATION_MAX_LENGTH = 120;
export const MAX_TITLE_PHRASES = 15;
export const TITLE_PHRASE_MIN_LENGTH = 2;
export const TITLE_PHRASE_MAX_LENGTH = 60;
export const MAX_TECHNOLOGIES = 12;

// Scout's one engine, as the server stores it. Its ranges and past runs are keyed so.
export const ENGINE = 'companies';

export function rangeFor(config: Scout, key: string): ScoutLimitRange {
  const base = config.limits.find((limit) => limit.key === key);
  if (!base) throw new Error(`No Scout limit named ${key}`);
  return base.by_engine?.[ENGINE] ?? base;
}

function tidyTitle(phrase: string): string {
  return phrase.replaceAll('"', ' ').split(/\s+/).filter(Boolean).join(' ');
}

/** Typed phrases as the server keeps them: spaces tidied, quotes dropped, too-short and repeated
 * ones left out. */
export function cleanTitlePhrases(phrases: string[]): string[] {
  const seen = new Set<string>();
  return phrases.map(tidyTitle).filter((phrase) => {
    const key = phrase.toLowerCase();
    if (phrase.length < TITLE_PHRASE_MIN_LENGTH || seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}

const WORK_MODES: WorkMode[] = ['remote', 'hybrid', 'onsite'];
const FIT_MODES: FitMode[] = ['wide', 'balanced', 'close'];
const RELOCATIONS: Relocation[] = ['none', 'metro', 'anywhere'];
const AGENCY_MODES: AgencyMode[] = ['include', 'find_employer', 'skip'];

// The form's labels, so the list of changes reads like the page.
const FIELD_LABELS: Record<Exclude<keyof ScoutSettingsPayload, 'engine' | 'limits'>, string> = {
  description: 'Describe the work',
  must_have: 'Must use',
  rule_out: 'Rule out',
  levels: 'Levels',
  title_families: 'Titles to search under',
  work_modes: 'Where',
  location: 'Location',
  relocation: 'Open to relocating',
  posted_within_days: 'Posted within',
  fit_mode: 'How strict',
  agency_mode: 'Agency listings',
};

function choices(values: readonly (string | number)[]): string {
  return values.map((value) => JSON.stringify(value)).join(' | ');
}

/** What a paste may hold, as plain text another model can follow. Built from the rules
 * readPastedSettings checks, so the two agree. */
export function pasteFormat(config: Scout): string {
  const limitLines = config.limits.map((limit) => {
    const range = rangeFor(config, limit.key);
    return `    "${limit.key}": whole number, ${range.minimum} to ${range.maximum} (default ${range.default}). ${range.label}: ${range.help}`;
  });
  const firstLimit = config.limits[0];
  const example = {
    description: 'Coordinating projects between clients, vendors and our own teams.',
    must_have: [],
    rule_out: [],
    levels: ['mid', 'senior'],
    title_families: ['project coordinator', 'project manager'],
    work_modes: ['remote'],
    location: 'Chicago, IL',
    relocation: 'none',
    posted_within_days: config.posted_within_options.at(-1) ?? null,
    fit_mode: 'balanced',
    agency_mode: 'skip',
    limits: firstLimit ? { [firstLimit.key]: rangeFor(config, firstLimit.key).default } : {},
  };
  const names = config.technology_names ?? [];

  return [
    'Write settings for Scout, a job search that finds leads for one person. Answer with one JSON object and nothing else.',
    'Every key is optional: a key you leave out keeps its current value. Use only these keys and values.',
    '',
    `"description": text, at most ${config.description_max_length} characters. The day-to-day work the person wants, in plain words. A model judging each job reads it as "What the person wants". A "no X" written here isn't enforced in code; put X in rule_out.`,
    `"must_have": list of technology names, at most ${MAX_TECHNOLOGIES}. With fit_mode "balanced" or "close", a job is kept only if its own work uses at least one of them (named in the title or requirements, not only as a nice-to-have). With "wide" they are only preferred: they rank jobs higher and leave none out. [] means no stack rule, and with "wide" ranks jobs by the skills in the person's own fact sheet. Never null. Use [] unless the person asked for particular technologies; never guess them.`,
    `"rule_out": list of technology names, at most ${MAX_TECHNOLOGIES}. Jobs that require any of them are left out. [] for none. Never null.`,
    `"levels": list of ${choices(LEVELS)}. One level either side of a pick is kept as a stretch. [] means any level except intern and manager; "manager" means managing people.`,
    `"title_families": list of job title phrases, at most ${MAX_TITLE_PHRASES}, each ${TITLE_PHRASE_MIN_LENGTH} to ${TITLE_PHRASE_MAX_LENGTH} characters. A job's title must hold every word of one of them, in any order, or name a must_have technology or its language. Developer, programmer and engineer count as the same word, and so do full-stack and fullstack. Keep them short, common and lowercase, with no level words ("backend engineer", not "Senior Backend Engineer II"). [] uses titles Scout read from the person's baselines.`,
    `"work_modes": list of ${choices(WORK_MODES)}. [] for any.`,
    `"location": text, at most ${LOCATION_MAX_LENGTH} characters: where the person lives, such as "Chicago, IL" or "US East Coast". "" for anywhere.`,
    `"relocation": ${choices(RELOCATIONS)}. For onsite and hybrid jobs: "none" means within commuting distance of location, "metro" means they'd move to one of the 50 or so largest US metro areas, "anywhere" means anywhere in the US.`,
    `"posted_within_days": ${choices(config.posted_within_options)} | null (any time).`,
    `"fit_mode": ${choices(FIT_MODES)}. How strict the search is: "wide" finds the most, keeping stretches and treating must_have as a preference; "balanced" requires must_have and keeps jobs the person meets most of; "close" requires must_have and keeps only near-complete matches. It never loosens rule_out or levels.`,
    `"agency_mode": ${choices(['include', 'skip'])}. Whether to keep jobs posted by staffing or recruiting agencies.`,
    '"limits": object of where a run stops; give only the ones to change:',
    ...limitLines,
    '',
    names.length
      ? `Technology names Callback knows (use these spellings; any other name is matched exactly as written): ${names.join(', ')}.`
      : 'Technology names are matched exactly as written.',
    '',
    'Example:',
    JSON.stringify(example, null, 2),
  ].join('\n');
}

export type PasteResult =
  | { ok: false; errors: string[] }
  | { ok: true; settings: ScoutSettingsPayload; changed: string[]; ignored: string[] };

function describe(value: unknown): string {
  return JSON.stringify(value) ?? String(value);
}

/** Pasted text without a Markdown code fence around it, as chat tools often add. */
function unfenced(text: string): string {
  const match = /^\s*```[\w-]*\s*\n([\s\S]*?)\n\s*```\s*$/.exec(text);
  return match ? match[1] : text;
}

/** A pasted JSON object of Scout settings, checked by the form's rules and laid over the form's
 * current values. Keys it leaves out keep their values; limits merge key by key. */
export function readPastedSettings(
  text: string,
  current: ScoutSettingsPayload,
  config: Scout,
): PasteResult {
  let data: unknown;
  try {
    data = JSON.parse(unfenced(text));
  } catch (error) {
    return { ok: false, errors: [`Not valid JSON: ${(error as Error).message}`] };
  }
  if (Array.isArray(data)) {
    return { ok: false, errors: ['Paste one search: a JSON object, not a list.'] };
  }
  if (data === null || typeof data !== 'object') {
    return { ok: false, errors: ['Paste a JSON object, such as {"levels": ["senior"]}.'] };
  }

  const input = data as Record<string, unknown>;
  const errors: string[] = [];
  const ignored: string[] = [];
  const next: ScoutSettingsPayload = { ...current, limits: { ...current.limits } };
  const names = new Map(
    (config.technology_names ?? []).map((name) => [name.toLowerCase(), name] as const),
  );

  function textField(key: 'description' | 'location', max: number) {
    const value = input[key];
    if (typeof value !== 'string') return errors.push(`${key}: must be text.`);
    const trimmed = value.trim();
    if (trimmed.length > max) {
      return errors.push(`${key}: ${trimmed.length} characters, at most ${max}.`);
    }
    next[key] = trimmed;
  }

  function oneOf<T extends string>(key: keyof ScoutSettingsPayload, allowed: T[]): T | undefined {
    const value = input[key];
    if (typeof value === 'string' && (allowed as string[]).includes(value)) return value as T;
    errors.push(`${key}: ${describe(value)} isn't one of ${allowed.join(', ')}.`);
  }

  function someOf<T extends string>(key: keyof ScoutSettingsPayload, allowed: T[]): T[] | undefined {
    const value = input[key];
    if (!Array.isArray(value)) {
      errors.push(`${key}: must be a list, such as ${describe(allowed.slice(0, 2))}.`);
      return;
    }
    const wrong = value.filter((item) => !(allowed as unknown[]).includes(item));
    if (wrong.length) {
      errors.push(`${key}: ${wrong.map(describe).join(', ')} not among ${allowed.join(', ')}.`);
      return;
    }
    return [...new Set(value as T[])];
  }

  function technologies(key: 'must_have' | 'rule_out') {
    const value = input[key];
    if (!Array.isArray(value)) {
      const hint = key === 'must_have' ? ' Use [] for no stack rule.' : ' Use [] for none.';
      return errors.push(`${key}: must be a list of technologies.${hint}`);
    }
    if (value.some((item) => typeof item !== 'string')) {
      return errors.push(`${key}: every item must be text.`);
    }
    const seen = new Set<string>();
    const cleaned: string[] = [];
    for (const item of value as string[]) {
      const tidy = item.split(/\s+/).filter(Boolean).join(' ');
      // The server's own spelling when it knows the name ("laravel" is "Laravel").
      const name = names.get(tidy.toLowerCase()) ?? tidy;
      if (name && !seen.has(name.toLowerCase())) {
        seen.add(name.toLowerCase());
        cleaned.push(name);
      }
    }
    if (cleaned.length > MAX_TECHNOLOGIES) {
      return errors.push(`${key}: ${cleaned.length} technologies, at most ${MAX_TECHNOLOGIES}.`);
    }
    next[key] = cleaned;
  }

  function titles() {
    const value = input.title_families;
    if (!Array.isArray(value) || value.some((item) => typeof item !== 'string')) {
      return errors.push('title_families: must be a list of title phrases.');
    }
    const bad = (value as string[]).filter((phrase) => {
      const length = tidyTitle(phrase).length;
      return length < TITLE_PHRASE_MIN_LENGTH || length > TITLE_PHRASE_MAX_LENGTH;
    });
    if (bad.length) {
      return errors.push(
        `title_families: each phrase must be ${TITLE_PHRASE_MIN_LENGTH} to ` +
          `${TITLE_PHRASE_MAX_LENGTH} characters (${bad.map(describe).join(', ')}).`,
      );
    }
    const cleaned = cleanTitlePhrases(value as string[]);
    if (cleaned.length > MAX_TITLE_PHRASES) {
      return errors.push(`title_families: ${cleaned.length} phrases, at most ${MAX_TITLE_PHRASES}.`);
    }
    next.title_families = cleaned;
  }

  function limits() {
    const value = input.limits;
    if (value === null || typeof value !== 'object' || Array.isArray(value)) {
      return errors.push('limits: must be an object, such as {"target_leads": 25}.');
    }
    const known = new Set(config.limits.map((limit) => limit.key));
    for (const [key, amount] of Object.entries(value)) {
      if (!known.has(key)) {
        ignored.push(`limits.${key}`);
        continue;
      }
      const range = rangeFor(config, key);
      if (
        typeof amount !== 'number' ||
        !Number.isInteger(amount) ||
        amount < range.minimum ||
        amount > range.maximum
      ) {
        errors.push(
          `limits.${key}: ${describe(amount)} must be a whole number from ` +
            `${range.minimum} to ${range.maximum}.`,
        );
        continue;
      }
      next.limits[key] = amount;
    }
  }

  for (const key of Object.keys(input)) {
    switch (key) {
      case 'description':
        textField(key, config.description_max_length);
        break;
      case 'location':
        textField(key, LOCATION_MAX_LENGTH);
        break;
      case 'must_have':
      case 'rule_out':
        technologies(key);
        break;
      case 'title_families':
        titles();
        break;
      case 'levels': {
        const levels = someOf<PostingLevel>(key, LEVELS);
        if (levels) next.levels = levels;
        break;
      }
      case 'work_modes': {
        const modes = someOf<WorkMode>(key, WORK_MODES);
        if (modes) next.work_modes = modes;
        break;
      }
      case 'fit_mode': {
        const fit = oneOf<FitMode>(key, FIT_MODES);
        if (fit) next.fit_mode = fit;
        break;
      }
      case 'relocation': {
        const relocation = oneOf<Relocation>(key, RELOCATIONS);
        if (relocation) next.relocation = relocation;
        break;
      }
      case 'agency_mode': {
        // The form keeps agency listings for the retired "find the employer" choice.
        const agency = oneOf<AgencyMode>(key, AGENCY_MODES);
        if (agency) next.agency_mode = agency === 'find_employer' ? 'include' : agency;
        break;
      }
      case 'posted_within_days': {
        const days = input[key];
        if (days === null || config.posted_within_options.includes(days as number)) {
          next.posted_within_days = days as number | null;
        } else {
          errors.push(
            `posted_within_days: ${describe(days)} isn't one of ` +
              `${config.posted_within_options.join(', ')} or null.`,
          );
        }
        break;
      }
      case 'limits':
        limits();
        break;
      // Every run uses the one engine; the server accepts and ignores it too.
      case 'engine':
        break;
      default:
        ignored.push(key);
    }
  }

  if (errors.length) return { ok: false, errors };

  const changed = (Object.keys(FIELD_LABELS) as (keyof typeof FIELD_LABELS)[])
    .filter((key) => describe(next[key]) !== describe(current[key]))
    .map((key) => FIELD_LABELS[key]);
  for (const limit of config.limits) {
    if (next.limits[limit.key] !== current.limits[limit.key]) {
      changed.push(rangeFor(config, limit.key).label);
    }
  }
  return { ok: true, settings: next, changed, ignored };
}
