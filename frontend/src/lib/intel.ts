// Shapes of the call and customer records (backend/app/intel/build.py, routers/records.py).

export type Segment = { speaker: "agent" | "customer"; text: string; at_seconds: number | null };
export type Said = Segment & { line: number; answered?: boolean | null };
export type Need = {
  key: string; label: string; value: string | null; state: "stated" | "inferred" | "unknown" | "conflicting";
  note: string | null; must_have: boolean; call_id: string | null; at: string | null;
};
export type Match = {
  id: string; unit_id: string; name: string; price: string; availability: string; availability_confirmed: boolean;
  availability_evidence: string; last_confirmed: string | null; budget_fit: { result: string; detail: string };
  meets: string[]; does_not_meet: string[]; missing_information: string[]; why: string | null; relations: string[];
};
export type Properties = {
  matched: Match[]; rejected: Match[]; discussed: Match[];
  searches: { at: string; for: Record<string, string>; matched: { unit_id: string; reasons: string[] }[];
    rejected: { name: string; does_not_meet: string[] }[] }[];
  documents: { id?: string; title: string }[];
};
export type Qualification = {
  indicators: { key: string; label: string; level: "high" | "medium" | "low" | "unknown"; because: string; evidence: string[] }[];
  barriers: { concern: string; category: string; status: string }[];
  factors: { factor: string; points: number; max: number; reason: string }[];
  score: number; temperature: string; how: string;
};
export type Concern = {
  id: string; text: string; exact_words: string | null; context: string | null; category: string; status: string;
  needs_human: boolean; recommended_response: string | null; source: string; call_id: string | null; at: string;
};
export type Action = {
  id: string; lead_id: string; call_id: string | null; kind: string; title: string; reason: string; evidence: string[];
  priority: number; due_at: string | null; status: string; edited_from: string | null; dismiss_reason: string | null;
  lead?: string; temperature?: string;
};
export type Conversation = {
  lines: number; customer_questions: Said[]; unresolved_questions: string[]; commitments: Said[];
  moments: (Said & { why?: string })[]; evidence: string[];
  tools: { tool: string; status: string; ok: boolean; ms: number | null; at_seconds: number | null }[];
};
export type Recording = {
  id: string | null; status: string; detail: string | null; duration?: number | null; expires_at?: string | null;
  can_play: boolean; can_download: boolean; can_delete: boolean;
};
export type CallRecord = {
  call: {
    id: string; provider: string; reference: string; channel: string; status: string; caller_number: string | null;
    called_number: string | null; started_at: string; ended_at: string | null; duration: number | null;
    ended_reason: string | null; disclosure_given_at: string | null; recording_consent: string;
    transcript_status: string; lead_id: string | null; lead: string | null; temperature: string | null;
  };
  intelligence: null | {
    conversation: Conversation; unsupported_claims: { said: string; problems: string[] }[]; fact_check: string;
    language_model: { status: string; model?: string; unverified_items_dropped?: number };
    requirements?: Need[]; qualification?: Qualification; properties?: Properties;
  };
  built_at: string | null; transcript: Segment[]; concerns: Concern[]; actions: Action[]; recording: Recording;
};
export type Profile = {
  customer: {
    id: string; name: string | null; phone: string | null; email: string | null; source: string; stage: string;
    temperature: string; score: number; salesperson: string | null; language: string | null; first_contact: string;
    last_interaction: string; projects: string[]; other_enquiries: { id: string; stage: string }[];
  };
  requirements: Need[]; qualification: Qualification; properties: Properties; concerns: Concern[]; actions: Action[];
  calls: { id: string; started_at: string; duration: number | null; status: string; channel: string; has_transcript: boolean }[];
  consents: { kind: string; status: string; method: string; evidence: string | null; at: string }[];
  messages: Message[]; deals: Deal[]; journey: { at: string; kind: string; text: string; ref: string | null }[];
};
export type Message = {
  id: string; lead_id: string; lead: string | null; channel: string; status: string; scheduled_at: string;
  sent_at: string | null; replied_at: string | null; attempts: number; error: string | null;
};
export type Deal = {
  id: string; lead_id: string; lead: string | null; title: string; stage: string; stage_label: string; outcome: string;
  amount: number | null; amount_text: string | null; property: string | null; expected_close: string | null;
  lost_reason: string | null; created_at: string; closed_at: string | null;
};
