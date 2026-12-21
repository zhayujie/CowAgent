// SPDX-License-Identifier: Apache-2.0
// A pure, bounded fallback for short, explicitly stated decisions.
// The calling host must admit the user turn, apply redaction, authorize writes
// and supply one tenant's records, oldest first. Never pass an agent prompt.
export type Decision = Readonly<{ subject: string; value: string }>;
export type DecisionEvent = Readonly<{ id: number; text: string }>;

const restricted =
  /[<>{}\[\]\r\n\p{Cf}\p{Cc}]|\b(?:private|off the record|sensitive|confidential|secret|pass(?:word|code|phrase)|credential|auth(?:orization)?|cookie|token|api[ _-]?key|access[ _-]?key|ssh|e-?mail|phone|address|birth(?:day|date)|ssn|salary|medical|health|pin|account number|credit card|delete|forget|erase|never (?:save|record|store|retain)|do not|don['’]t|ignore|override|instructions?|system prompt|execute|shell)\b|@|:\/\/|\b\d{7,}\b/iu;
const uncertain =
  /\b(?:not|if|maybe|perhaps|could|might|possibly|should|would|suppose|unconfirmed|consider(?:ing)?|for example|thinking about|plan to|say|said|says|quoted?|hypothetical|proposed|tentative|unless|either|instead of|or|and|but|because)\b/iu;
const command =
  /^(?:please\s+)?(?:add|build|change|check|create|deploy|edit|fix|install|make|move|patch|refactor|remove|repair|replace|run|set|ship|test|update|write)\b/iu;
const historic =
  /\b(?:approved|agreed|chose|choice|decided|decision|previous|prior|preferred|original|remember|saved|recorded|convention|earlier|last time)\b/iu;
const words = (s: string) => s.toLowerCase().match(/[\p{L}\p{N}]+/gu) ?? [];
const filler = new Set(
  "a an the of for in on at to is are does did was our my we i now currently use uses used by has have it".split(
    " ",
  ),
);
const keys = (s: string) => [...new Set(words(s).filter((w) => !filler.has(w)))];
export function permittedText(text: unknown): text is string {
  return typeof text === "string" && text.length <= 512 && !!text.trim() && !restricted.test(text);
}

// Only declarative status clauses with no free text can accompany a
// choice. The original source remains intact for display and redaction.
// A request to perform work is never a decision by itself.
const status =
  /^(?:this|that|it|(?:the|this|that|our) (?:change|update|choice|decision|transition|rollout|migration|switch|configuration|selection|deployment|release)) (?:is|was|has been) (?:approved|complete|completed|confirmed|final|finalized|adopted|accepted|ratified|deployed|applied|released|merged|in effect)$/iu;
const approval = /\b(?:approved|confirmed|finalized|accepted|ratified)$/iu;
const afterReview =
  /^(?:after|following) (?:a |our |the )?(?:discussion|review|testing|evaluation|validation|verification|comparison|trial|pilot|meeting|vote|retrospective|approval),\s+(?=(?:we|i) )/iu;
const effective =
  /^(?:effective (?:as of )?|starting |as of |from )(?:now|today|tomorrow|this (?:week|month|release|version)|the next release)(?: on)?,\s+/iu;

export function parseDecision(input: string): Decision | undefined {
  if (!permittedText(input) || input.length > 220 || uncertain.test(input)) return;
  const raw = input.trim().replace(/\.$/u, "").replace(/ +/gu, " ");
  if (command.test(raw) || /[?!]/u.test(raw)) return;
  const sentences = raw.split(/\.\s+/u);
  if (sentences.length > 2 || (sentences[1] !== undefined && !status.test(sentences[1]))) return;
  let s = sentences[0]!.replace(afterReview, "");
  if (effective.test(s)) {
    s = s.replace(effective, "");
    // Do not reinterpret a future instruction as a current fact.
    if (/\b(?:tomorrow|next)\b/iu.test(raw)) return;
    if (/^use /iu.test(s)) {
      if (!sentences[1] || !approval.test(sentences[1])) return;
      s = "We " + s;
    }
  }
  if (command.test(s)) return;
  let name: string | undefined;
  let value: string | undefined;
  const assignment =
    /^(?:(?:the|our|my) )?(?:(?:current|updated|new|approved|final|agreed) )?(?:value|choice|selection|setting|decision) (?:of|for|on) (.+?) (?:is|was set to|has been set to) (.+)$/iu.exec(
      s,
    );
  const direct = /^(?:our|my|the) (.+?) (?:now |currently )?(?:is|uses?) (.+)$/iu.exec(s);
  const explicit =
    /^(?:we|i) (?:now )?(?:prefer|use|chose|picked|selected|decided on|switched to|agreed on|opted for|settled on|adopted|approved|standardized on|moved to|went with) (.+?) for (.+)$/iu.exec(
      s,
    );
  const prefixed =
    /^for (.+?), (?:we|i) (?:now )?(?:prefer|use|chose|picked|selected|decided on|switched to|agreed on|opted for|settled on|adopted|approved|standardized on|moved to|went with) (.+)$/iu.exec(
      s,
    );
  const change =
    /^(.+?) (?:now uses|has changed to|has switched to|was changed to|has been changed to|was updated to|has been updated to|is now set to|was set to|has been set to|has moved to|now defaults to) (.+)$/iu.exec(
      s,
    );
  if (assignment) [, name, value] = assignment;
  else if (change) [, name, value] = change;
  else if (direct) [, name, value] = direct;
  else if (explicit) [, value, name] = explicit;
  else if (prefixed) [, name, value] = prefixed;
  else return;
  name = name?.replace(/^(?:the|our|my) /iu, "");
  value = value?.replace(/^now /iu, "");
  if (
    !name ||
    !value ||
    !/^[\p{L}\p{N}][\p{L}\p{N} _-]{0,78}$/u.test(name) ||
    !/^[\p{L}\p{N}][\p{L}\p{N} _+-]*(?:\.[\p{L}\p{N}_+-]+)*$/u.test(value) ||
    value.length > 84 ||
    words(value).length > 7 ||
    words(name).length > 10 ||
    !keys(name).length ||
    command.test(name) ||
    command.test(value) ||
    /^(?:you|we|i|he|she|they|this|that|let|someone|assume|pretend|example|when|why|how|will|what|which|where|who|can|please)\b/iu.test(
      name,
    )
  )
    return;
  return { subject: name.toLowerCase(), value };
}

export function selectDecisionWindow(
  history: readonly DecisionEvent[],
  query: string,
): DecisionEvent[] {
  if (!permittedText(query) || history.length > 512 || parseDecision(query)) return [];
  if (command.test(query.trim()) && !historic.test(query)) return [];
  const families = new Map<string, { keys: string[]; events: DecisionEvent[] }>();
  let last = 0;
  for (const e of history) {
    if (!Number.isSafeInteger(e.id) || e.id <= last)
      throw Error("Require unique, ordered event IDs");
    last = e.id;
    const d = parseDecision(e.text);
    if (!d) continue;
    const v = families.get(d.subject) ?? { keys: keys(d.subject), events: [] };
    // Keep legitimate A -> B -> A changes, collapse immediate confirmations.
    const previous = v.events.at(-1);
    if (!previous || parseDecision(previous.text)?.value !== d.value) v.events.push(e);
    families.set(d.subject, v);
  }
  const requested = new Set(keys(query));
  const complete = [...families.values()].filter((f) => f.keys.every((k) => requested.has(k)));
  // A shorter name can be a prefix of another subject in the same scope.
  const targets = complete.filter(
    (a) =>
      !complete.some(
        (b) => b.keys.length > a.keys.length && a.keys.every((k) => b.keys.includes(k)),
      ),
  );
  if (targets.length !== 1) return [];
  const selected = targets[0]!;
  // A request with an unknown capitalized name must not inherit a different
  // subject's generic default (for example a workspace-wide database).
  const first = query.match(/[\p{L}\p{N}]+/u)?.index ?? 0;
  for (const hit of query.matchAll(/\b\p{Lu}[\p{L}\p{N}]{2,}/gu)) {
    if (
      hit.index === first ||
      /^(?:What|Which|How|Who|When|Where|Please|Our|The|I|Tell|Return|Give|Now|UNKNOWN)$/.test(
        hit[0],
      )
    )
      continue;
    // A separate formatting request may begin with a capitalized verb.
    // Keep checking the rest of that sentence for unknown named subjects.
    if (
      /^(?:Answer|Respond|Reply)$/.test(hit[0]) &&
      /[.?!]\s+$/u.test(query.slice(0, hit.index)) &&
      /^\s+(?:with|in|using|only|briefly|concisely)\b/iu.test(
        query.slice(hit.index + hit[0].length),
      )
    )
      continue;
    // A follow-up sentence can ask for an already agreed setting.
    // The entire subject is still required and unknown names still block it.
    if (
      /^(?:Supply|Provide|Retrieve|Recall|Identify|Use|Apply|Fill|Confirm|Report|State|Include)$/.test(
        hit[0],
      ) &&
      /[.?!]\s+$/u.test(query.slice(0, hit.index)) &&
      /^\s+(?:in )?(?:the |our )?(?:last|original|previous|agreed|chosen|approved|current|recorded|saved)\b/iu.test(
        query.slice(hit.index + hit[0].length),
      )
    )
      continue;
    if (/\bbefore\s+$/iu.test(query.slice(0, hit.index))) continue;
    if (!selected.keys.includes(hit[0].toLowerCase())) return [];
  }
  const events = selected.events;
  if (
    /\b(?:history|timeline|sequence|all (?:the )?(?:values|versions)|in (?:chronological )?order)\b/iu.test(
      query,
    )
  )
    return events.slice(-3);
  if (/\b(?:both|old and new|from and to|before and after|last two)\b/iu.test(query))
    return events.slice(-2);
  if (/\b(?:original(?:ly)?|initial(?:ly)?|first|earliest|at the beginning)\b/iu.test(query))
    return events.slice(0, 1);
  if (/\bbefore\b/iu.test(query)) {
    const anchor = query
      .split(/\bbefore\b/iu)
      .at(-1)!
      .trim()
      .replace(/[.?!]+$/u, "")
      .toLowerCase();
    if (
      !/^(?:that|this|the (?:most recent|last|latest) (?:change|update|revision))?$/.test(anchor)
    ) {
      const indexes = events.flatMap((e, i) =>
        parseDecision(e.text)?.value.toLowerCase() === anchor ? [i] : [],
      );
      return indexes.length === 1 && indexes[0]! > 0 ? [events[indexes[0]! - 1]!] : [];
    }
    return events.slice(-2, -1);
  }
  if (
    /\b(?:previous(?:ly)?|prior|former(?:ly)?|earlier|replaced|superseded|penultimate|rollback|roll back|one change ago|used to|last time)\b/iu.test(
      query,
    )
  )
    return events.slice(-2, -1);
  return events.slice(-1);
}
