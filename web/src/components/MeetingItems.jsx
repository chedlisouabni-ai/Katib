import { useState } from "react";
import { AlertTriangle, BadgeCheck, Check, HelpCircle, Pencil, Quote, ShieldQuestion, Trash2, UserRound, UserX, X } from "lucide-react";

import { api, formatTimestamp } from "../api.js";
import { useI18n } from "../i18n.jsx";

// Flags that make an item uncertain even when the quote was found.
const DOUBT_FLAGS = new Set([
  "quote_fuzzy_match",
  "pronoun_unresolved",
  "proposal_without_agreement",
  "owner_is_voice_label",
  "voice_label_answered",
  "speaker_unknown",
  "recipient_is_unknown_speaker",
  "due_vague",
  "hypothesis",
  "not_phrased_as_question",
  "legacy_unverified",
]);
// How the owner was found: from the words themselves, or a guess from context.
const OWNER_SURE = new Set(["named_subject", "addressed", "speaker_first_person", "manual"]);

/** verified | uncertain | doubtful, from the confidence, the quote match and the flags. */
export function itemState(item) {
  const flags = (item.flags || []).map((f) => f.split(":")[0]);
  if (item.confidence === "low") return "doubtful";
  const fuzzy = item.evidence?.match === "fuzzy";
  if (item.confidence === "high" && !fuzzy && !flags.some((f) => DOUBT_FLAGS.has(f) || f.startsWith("text_replaced"))) return "verified";
  return "uncertain";
}

export function ownerState(item) {
  if (!item.owner) return "unknown";
  const flags = (item.flags || []).map((f) => f.split(":")[0]);
  if (!OWNER_SURE.has(item.owner_basis) || flags.includes("owner_is_voice_label") || flags.includes("voice_label_answered")) return "hypothesis";
  return "known";
}

function flagText(flag, t) {
  const [name, ...rest] = flag.split(":");
  if (name === "merged_duplicate") return null; // nothing for the reader to check
  const value = rest.join(":");
  if (name.startsWith("text_replaced")) return t("ui.flag.text_replaced");
  const key = `ui.flag.${name}`;
  const text = t(key, { value });
  return text === key ? null : text;
}

export function Evidence({ evidence, onSeek, compact = false }) {
  const { t } = useI18n();
  if (!evidence?.quote) return null;
  return (
    <div className={`evidence${compact ? " evidence-compact" : ""}${evidence.match === "fuzzy" ? " is-fuzzy" : ""}`}>
      <Quote size={13} className="evidence-icon" />
      <span className="evidence-quote">
        {evidence.speaker ? <strong>{evidence.speaker}: </strong> : null}“{evidence.quote}”
      </span>
      <button type="button" className="evidence-stamp evidence-seek" onClick={() => onSeek?.(evidence.t_start)} title={t("ui.item.play_quote")}>
        [{formatTimestamp(evidence.t_start)}]
      </button>
      {evidence.match === "fuzzy" ? <span className="evidence-fuzzy">{t("ui.item.quote_fuzzy")}</span> : null}
    </div>
  );
}

export function ItemStatus({ item }) {
  const { t } = useI18n();
  const state = itemState(item);
  const Icon = state === "verified" ? BadgeCheck : state === "doubtful" ? AlertTriangle : ShieldQuestion;
  const notes = (item.flags || []).map((f) => flagText(f, t)).filter(Boolean);
  return (
    <div className="item-flags">
      <span className={`item-state state-${state}`} title={t(`ui.item.state_${state}_hint`)}>
        <Icon size={12} />
        {t(`ui.item.state_${state}`)}
      </span>
      {notes.map((note) => (
        <span className="item-flag" key={note}>
          {note}
        </span>
      ))}
    </div>
  );
}

function ItemControls({ meetingId, item, onChanged, onToast, editing, setEditing }) {
  const { t } = useI18n();
  const [busy, setBusy] = useState(false);
  const remove = async () => {
    setBusy(true);
    try {
      await api.removeItem(meetingId, item.id);
      onToast?.({
        type: "info",
        message: t("ui.item.removed"),
        action: {
          label: t("ui.common.undo"),
          run: () =>
            api
              .restoreItem(meetingId, item.id)
              .then(() => onChanged?.())
              .catch((error) => onToast?.({ type: "error", message: error.message })),
        },
      });
      onChanged?.();
    } catch (error) {
      onToast?.({ type: "error", message: error.message });
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="item-controls">
      <button type="button" className="icon-button" onClick={() => setEditing(!editing)} title={t("ui.item.edit")} aria-label={t("ui.item.edit")} aria-expanded={editing}>
        <Pencil size={14} />
      </button>
      <button type="button" className="icon-button" onClick={remove} disabled={busy} title={t("ui.item.remove")} aria-label={t("ui.item.remove")}>
        <Trash2 size={14} />
      </button>
    </div>
  );
}

/** Correct an item: its text, and for an action who, for whom and when. */
function ItemEditor({ meetingId, item, people = null, onDone, onToast }) {
  const { t } = useI18n();
  const isAction = people !== null;
  const [text, setText] = useState(item.text || "");
  const [owner, setOwner] = useState(item.owner || "");
  const [recipient, setRecipient] = useState(item.recipient || "");
  const [due, setDue] = useState(item.due || "");
  const [saving, setSaving] = useState(false);
  const save = async (event) => {
    event.preventDefault();
    const wanted = isAction ? { text: text.trim(), owner: owner.trim(), recipient: recipient.trim(), due } : { text: text.trim() };
    const changes = Object.fromEntries(Object.entries(wanted).filter(([key, value]) => value !== (item[key] || "")));
    if (!Object.keys(changes).length) return onDone(false);
    setSaving(true);
    try {
      await api.updateItem(meetingId, item.id, changes);
      onDone(true);
    } catch (error) {
      onToast?.({ type: "error", message: error.message });
    } finally {
      setSaving(false);
    }
  };
  return (
    <form className="item-editor" onSubmit={save} onKeyDown={(e) => e.key === "Escape" && onDone(false)}>
      <label className="item-editor-text">
        <span>{t("ui.item.text")}</span>
        <textarea rows={2} value={text} onChange={(e) => setText(e.target.value)} maxLength={600} autoFocus />
      </label>
      {isAction ? (
        <>
          <label>
            <span>{t("ui.item.owner")}</span>
            <input value={owner} onChange={(e) => setOwner(e.target.value)} placeholder={t("ui.item.unknown")} list={`people-${item.id}`} />
          </label>
          <label>
            <span>{t("ui.item.recipient")}</span>
            <input value={recipient} onChange={(e) => setRecipient(e.target.value)} placeholder={t("ui.item.none")} list={`people-${item.id}`} />
          </label>
          <label>
            <span>{t("ui.item.due")}</span>
            <input type="date" value={due} onChange={(e) => setDue(e.target.value)} />
          </label>
          <datalist id={`people-${item.id}`}>
            {people.map((name) => (
              <option key={name} value={name} />
            ))}
          </datalist>
        </>
      ) : null}
      <div className="item-editor-actions">
        <button type="button" className="btn btn-quiet btn-small" onClick={() => onDone(false)}>
          <X size={13} /> {t("ui.common.cancel")}
        </button>
        <button type="submit" className="btn btn-primary btn-small" disabled={saving || !text.trim()}>
          <Check size={13} /> {saving ? t("ui.common.saving") : t("ui.common.save")}
        </button>
      </div>
    </form>
  );
}

function TextRow({ item, marker, className, meetingId, onChanged, onToast, onSeek, state = true }) {
  const [editing, setEditing] = useState(false);
  return (
    <li className={className}>
      {marker}
      <div className="item-body">
        {editing ? (
          <ItemEditor
            meetingId={meetingId}
            item={item}
            onToast={onToast}
            onDone={(changed) => {
              setEditing(false);
              if (changed) onChanged?.();
            }}
          />
        ) : (
          <div className="item-head">
            <p className="item-text">{item.text}</p>
            <ItemControls meetingId={meetingId} item={item} onChanged={onChanged} onToast={onToast} editing={editing} setEditing={setEditing} />
          </div>
        )}
        <Evidence evidence={item.evidence} compact onSeek={onSeek} />
        {state ? <ItemStatus item={item} /> : null}
      </div>
    </li>
  );
}

export function DecisionRow({ index, ...props }) {
  return <TextRow {...props} className={`decision item-${itemState(props.item)}`} marker={<span className="item-num">{String(index + 1).padStart(2, "0")}</span>} />;
}

export function QuestionRow(props) {
  return <TextRow {...props} className={`item-${itemState(props.item)}`} marker={<HelpCircle size={15} className="question-icon" />} />;
}

export function KeyPointRow(props) {
  return <TextRow {...props} className="key-point" state={false} marker={<span className="key-point-dot" aria-hidden="true" />} />;
}

export function ActionRow({ item, index, people = [], meetingId, onChanged, onToast, onSeek }) {
  const { t, formatDay } = useI18n();
  const [editing, setEditing] = useState(false);
  const owner = ownerState(item);
  const due = item.due && /^\d{4}-\d{2}-\d{2}$/.test(item.due) ? formatDay(item.due) : item.due_text || null;
  const OwnerIcon = owner === "unknown" ? UserX : UserRound;
  return (
    <li className={`action-row item-${itemState(item)}`}>
      <span className="item-num">{String(index + 1).padStart(2, "0")}</span>
      <div className="item-body">
        <div className="item-head">
          <p className="action-task item-text">{editing ? "" : item.text}</p>
          <ItemControls meetingId={meetingId} item={item} onChanged={onChanged} onToast={onToast} editing={editing} setEditing={setEditing} />
        </div>
        {editing ? (
          <ItemEditor
            meetingId={meetingId}
            item={item}
            people={people}
            onToast={onToast}
            onDone={(changed) => {
              setEditing(false);
              if (changed) onChanged?.();
            }}
          />
        ) : (
          <div className="action-meta">
            <span className={`meta-chip owner-${owner}`} title={t(`ui.owner_basis.${item.owner_basis || "none"}`)}>
              <OwnerIcon size={12} />
              {t("ui.item.owner")}{" "}
              <strong>{item.owner || t("ui.item.unknown")}</strong>
              {owner === "hypothesis" ? <em className="owner-tag">{t("ui.item.hypothesis")}</em> : null}
            </span>
            {item.requested_by ? (
              <span className="meta-chip">
                {t("ui.item.requested_by")} <strong>{item.requested_by}</strong>
              </span>
            ) : null}
            {item.recipient ? (
              <span className="meta-chip">
                {t("ui.item.recipient")} <strong>{item.recipient}</strong>
              </span>
            ) : null}
            {due ? (
              <span className="meta-chip">
                {t("ui.item.due")} <strong title={item.due_text || item.due}>{due}</strong>
              </span>
            ) : (
              <span className="meta-chip is-faint">{t("ui.item.no_due")}</span>
            )}
            {item.mentioned?.length ? <span className="meta-chip is-faint">{t("ui.item.mentioned", { names: item.mentioned.join(", ") })}</span> : null}
          </div>
        )}
        <Evidence evidence={item.evidence} compact onSeek={onSeek} />
        <ItemStatus item={item} />
      </div>
    </li>
  );
}
