import { describe, expect, it } from "vitest";
import type { AskAnswer, AskSource } from "../types";
import { answeredLine, sourceCredit, sourcePlace } from "./AskPacket";

const source: AskSource = {
  number: 1,
  page: 2,
  text: "Continue insulin glargine 18 units at bedtime.",
  line: "Continue insulin glargine 18 units at bedtime.",
  kind: "page",
  medication_id: null,
  used: true,
};

const answer: AskAnswer = {
  answer: "18 units at bedtime [1].",
  found: true,
  asked_model: true,
  sources: [source],
  notes: [],
  model: "qwen3.5-2b",
  seconds: 8.6,
  tokens: { question: 400, answer: 20 },
};

describe("sourcePlace", () => {
  it("names the page a passage is on", () => {
    expect(sourcePlace(source)).toBe("Page 2");
  });
  it("says when a passage is a row of the medication list", () => {
    expect(sourcePlace({ ...source, kind: "list" })).toBe("Medication list, read from page 2");
    expect(sourcePlace({ ...source, kind: "list", page: null })).toBe("Medication list");
    expect(sourcePlace({ ...source, kind: "whole_list", page: null })).toBe("The medication list");
  });
});

describe("answeredLine", () => {
  it("says which model wrote the answer, how long it took and from how much", () => {
    expect(answeredLine(answer)).toBe(
      "Written by the AI model qwen3.5-2b in 9 seconds, from 1 passage of this packet.",
    );
  });
  it("says so when the model was not asked", () => {
    expect(answeredLine({ ...answer, asked_model: false, sources: [] })).toBe(
      "Nothing in this packet matched, so the AI model was not asked.",
    );
  });
});

const published: AskSource = {
  number: 1,
  page: null,
  text: "Dosages above 400 mg per day have not been studied.",
  line: null,
  kind: "published",
  medication_id: null,
  used: true,
  title: "FDA drug label: metoprolol succinate, oral",
  document_kind: "label",
  heading: "Dosage and administration",
  publisher: "U.S. Food and Drug Administration",
  dated: "2026-06-29",
  url: "https://dailymed.nlm.nih.gov/dailymed/drugInfo.cfm?setid=aaa",
  license: "Public domain (CC0 1.0, openFDA)",
};

describe("a passage of a published source", () => {
  it("is named by its source and section, never by a page of the packet", () => {
    expect(sourcePlace(published)).toBe(
      "FDA drug label: metoprolol succinate, oral. Dosage and administration",
    );
  });
  it("says who published it, when, and on what terms", () => {
    expect(sourceCredit(published)).toBe(
      "U.S. Food and Drug Administration · label dated 2026-06-29 · Public domain (CC0 1.0, openFDA)",
    );
    expect(sourceCredit({ ...published, dated: undefined })).toBe(
      "U.S. Food and Drug Administration · Public domain (CC0 1.0, openFDA)",
    );
  });
  it("says published, not label, for a paper", () => {
    expect(
      sourceCredit({
        ...published,
        document_kind: "guideline",
        publisher: "MMWR Recommendations and Reports",
        dated: "2022",
        license: "Public domain (CC0 1.0)",
      }),
    ).toBe("MMWR Recommendations and Reports · published 2022 · Public domain (CC0 1.0)");
  });
  it("is counted as published sources under the answer", () => {
    const fromSources: AskAnswer = { ...answer, scope: "published", sources: [published] };
    expect(answeredLine(fromSources)).toBe(
      "Written by the AI model qwen3.5-2b in 9 seconds, from 1 passage of published sources.",
    );
    expect(answeredLine({ ...fromSources, asked_model: false, sources: [] })).toBe(
      "Nothing in the published sources matched, so the AI model was not asked.",
    );
  });
});
