import { useRef, useState, type FormEvent } from "react";
import { askPacket } from "../api";
import type { AskAnswer, AskScope, AskSource, Evidence } from "../types";

// Where a looked-up passage is, in words.
export function sourcePlace(source: AskSource): string {
  if (source.kind === "published") {
    const title = source.title || "Published source";
    return source.heading ? `${title}. ${source.heading}` : title;
  }
  if (source.kind === "whole_list") return "The medication list";
  if (source.kind === "list") {
    return source.page ? `Medication list, read from page ${source.page}` : "Medication list";
  }
  return source.page ? `Page ${source.page}` : "This packet";
}

// Who published a passage, when, and on what terms, on one line.
export function sourceCredit(source: AskSource): string {
  const dated = source.dated
    ? source.document_kind === "label" || !source.document_kind
      ? `label dated ${source.dated}`
      : `published ${source.dated}`
    : "";
  return [source.publisher, dated, source.license]
    .filter(Boolean)
    .join(" · ");
}

// The line under an answer: what answered, how long it took, from how much.
export function answeredLine(answer: AskAnswer): string {
  const published = answer.scope === "published";
  const count = answer.sources.length;
  const passages = `${count} ${count === 1 ? "passage" : "passages"}`;
  if (!answer.asked_model) {
    return published
      ? "Nothing in the published sources matched, so the AI model was not asked."
      : "Nothing in this packet matched, so the AI model was not asked.";
  }
  const took = answer.seconds >= 1 ? `${Math.round(answer.seconds)} seconds` : "under a second";
  const from = published ? `${passages} of published sources` : `${passages} of this packet`;
  return `Written by the AI model ${answer.model} in ${took}, from ${from}.`;
}

// Ask a question about the open packet. The app looks up the passages that
// match, and a small AI model answers from those passages only. Nothing here
// is saved or changes the packet: it is a way to find the place on the page.
export function AskPacket({
  caseId,
  published = 0,
  papers = 0,
  onEvidence,
}: {
  caseId: string;
  // How many documents the library of published sources holds. With none,
  // the choice of where to look is not offered.
  published?: number;
  // How many of them are papers and guidelines, not drug labels.
  papers?: number;
  onEvidence: (evidence: Evidence) => void;
}) {
  const [question, setQuestion] = useState("");
  const [scope, setScope] = useState<AskScope>("packet");
  const [asking, setAsking] = useState(false);
  const [answer, setAnswer] = useState<AskAnswer | null>(null);
  const [asked, setAsked] = useState("");
  const [failure, setFailure] = useState<string | null>(null);
  const busy = useRef(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    const text = question.trim();
    // A quick second click or Enter does not ask twice.
    if (busy.current || text.length < 2) return;
    busy.current = true;
    setAsking(true);
    setFailure(null);
    try {
      setAnswer(await askPacket(caseId, text, scope));
      setAsked(text);
    } catch (error) {
      setFailure(error instanceof Error ? error.message : "The question was not answered.");
    } finally {
      busy.current = false;
      setAsking(false);
    }
  }

  function show(source: AskSource) {
    if (!source.page) return;
    onEvidence({
      medication_id: source.medication_id,
      medication_name: "",
      page: source.page,
      source_text: source.line || "",
    });
  }

  // The passages the answer names come first. The rest of what was looked
  // up folds away, so the page stays close under the answer.
  const used = answer ? answer.sources.filter((source) => source.used) : [];
  const shown = answer ? (used.length ? used : answer.sources) : [];
  const rest = answer && used.length ? answer.sources.filter((source) => !source.used) : [];

  function passage(source: AskSource) {
    return (
      <li key={source.number} className={source.used ? "used" : undefined}>
        <div className="ask-source-head">
          <strong>
            {source.number}. {sourcePlace(source)}
          </strong>
          {source.used ? <em>Used in the answer</em> : null}
          {source.page ? (
            <button type="button" className="btn" onClick={() => show(source)}>
              Show page {source.page}
            </button>
          ) : null}
          {source.kind === "published" && source.url ? (
            <a className="btn" href={source.url} target="_blank" rel="noopener noreferrer">
              Open the source<span className="said-only"> (opens in a new tab)</span>
            </a>
          ) : null}
        </div>
        {source.kind === "published" ? <p className="ask-credit">{sourceCredit(source)}</p> : null}
        <p>{source.text}</p>
      </li>
    );
  }

  return (
    <details className="ask">
      <summary>Ask about this packet</summary>
      <form className="ask-form" onSubmit={(event) => void submit(event)}>
        {published > 0 ? (
          <fieldset className="ask-scope">
            <legend>Where to look</legend>
            <label>
              <input
                type="radio"
                name="ask-scope"
                checked={scope === "packet"}
                onChange={() => setScope("packet")}
              />
              This packet
            </label>
            <label>
              <input
                type="radio"
                name="ask-scope"
                checked={scope === "published"}
                onChange={() => setScope("published")}
              />
              {papers > 0
                ? "Published sources (FDA drug labels, guidelines and studies)"
                : "Published sources (FDA drug labels)"}
            </label>
          </fieldset>
        ) : null}
        <label className="named-field" htmlFor="ask-question">
          <span>
            {scope === "published"
              ? "Your question, answered from published sources only. Name the medication or drug class."
              : "Your question, answered from this packet only"}
          </span>
        </label>
        <div className="ask-row">
          <input
            id="ask-question"
            type="text"
            value={question}
            maxLength={300}
            autoComplete="off"
            onChange={(event) => setQuestion(event.target.value)}
          />
          <button type="submit" className="btn primary" disabled={asking || question.trim().length < 2}>
            {asking ? "Asking…" : "Ask"}
          </button>
        </div>
      </form>
      <div role="status" className="ask-status">
        {asking ? (
          <p>
            {scope === "published"
              ? "Looking through the published sources and asking the AI model. This can take up to a minute."
              : "Looking through the packet and asking the AI model. This can take up to a minute."}
          </p>
        ) : null}
      </div>
      {failure && !asking ? (
        <div className="banner bad" role="alert">
          The question was not answered. {failure} Your question is still in the box: choose Ask to
          try again.
        </div>
      ) : null}
      {answer && !asking ? (
        <section className="ask-answer" aria-label="Answer">
          <p className="ask-asked">You asked: {asked}</p>
          <p className="ask-from">
            {answer.scope === "published"
              ? "From published sources. This is what the source says, not what this patient's packet says."
              : "From this packet."}
          </p>
          <p className="ask-text">{answer.answer}</p>
          {answer.notes.map((note) => (
            <p key={note} className="banner">
              {note}
            </p>
          ))}
          <p className="findings-note">
            {answeredLine(answer)}
            {answer.asked_model
              ? answer.scope === "published"
                ? " It can be wrong. Open the source and check it before relying on it. It is not medical advice. Nothing here is saved or changes the packet."
                : " It can be wrong. Check it against the page before relying on it. Nothing here is saved or changes the packet."
              : ""}
          </p>
          {shown.length ? <ol className="ask-sources">{shown.map(passage)}</ol> : null}
          {rest.length ? (
            <details className="ask-more">
              <summary>
                Show the other {rest.length} {rest.length === 1 ? "passage" : "passages"} that{" "}
                {rest.length === 1 ? "was" : "were"} looked up
              </summary>
              <ol className="ask-sources">{rest.map(passage)}</ol>
            </details>
          ) : null}
        </section>
      ) : null}
    </details>
  );
}
