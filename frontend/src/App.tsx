import { scrollStyle } from "./lib/motion";
import { useEffect, useMemo, useRef, useState } from "react";
import {
  fetchCase,
  fetchCases,
  fetchMe,
  locate,
  logout,
  postDecision,
  postHistoryCheck,
  postPatientName,
  postPatientRecord,
  type PatientRecordAction,
  postCancelOrder,
  postOrder,
  postPrescription,
  postPriorAuth,
  postRoute,
  postSend,
  postSignOff,
  postWarning,
  resetCase,
  SignedOutError,
  dismissUpload,
  fetchUploads,
  uploadFile,
  type UploadStatus,
} from "./api";
import { AccessLog } from "./components/AccessLog";
import { Backups } from "./components/Backups";
import { AdjusterColumn } from "./components/AdjusterColumn";
import { Connections } from "./components/Connections";
import { Find } from "./components/Find";
import { ShareLink } from "./components/ShareLink";
import { useNarrow } from "./lib/narrow";
import { HandoffColumn } from "./components/HandoffColumn";
import { Home } from "./components/Home";
import { Login } from "./components/Login";
import { OwnPassword } from "./components/OwnPassword";
import { RecoveryCodes, usedRecoveryLine } from "./components/RecoveryCodes";
import { AskPacket } from "./components/AskPacket";
import { PageView } from "./components/PageView";
import { PatientName } from "./components/PatientName";
import { PatientRecord } from "./components/PatientRecord";
import { Profile } from "./components/Profile";
import { UserMenu } from "./components/UserMenu";
import { ReviewColumn } from "./components/ReviewColumn";
import type { SignedIn } from "./api";
import { idleNotice, idleStep } from "./lib/idle";
import { patientPackets, plainWritten } from "./lib/people";
import { parseRoute, routeHash, type Route } from "./lib/route";
import {
  ASK_LIMIT_MS,
  anyReading,
  FAILED_SHOWN,
  failedNotShown,
  finished,
  nextDelay,
  readingCount,
  readingLine,
  readingTitle,
  uploadLine,
} from "./lib/upload";
import {
  attentionFirst,
  listLine,
  nextCase,
  SHORTCUTS,
  stepMedication,
  worklist,
} from "./lib/review";
import type { PacketStatus } from "./lib/review";
import type {
  CaseDetail,
  CaseSummary,
  Decision,
  DecisionAction,
  Evidence,
  FieldKey,
  Medication,
  MyPrescription,
  OrderDraft,
  OrderWarning,
  OutboundDestination,
  PriorAuthDraft,
  Rect,
  User,
} from "./types";
import { FIELD_KEYS } from "./types";

// What a reviewer should know about how a packet arrived, because it changes
// how hard to look. Labels that only say how a practice packet was made are
// not shown.
// A patient with more packets than this folds them behind a button on a phone.
const FOLD_OVER = 5;

const SET_LABELS: Record<string, string> = {
  inbox: "Inbox",
};

export function App() {
  const [cases, setCases] = useState<CaseSummary[]>([]);
  const [caseId, setCaseId] = useState<string | null>(null);
  const [uploading, setUploading] = useState<string | null>(null);
  // Files that are being read, or could not be read. They show in the list.
  const [waiting, setWaiting] = useState<UploadStatus[]>([]);
  // Files waiting beyond the rows shown, when a great many were sent at once.
  const [moreWaiting, setMoreWaiting] = useState(0);
  // Every file being read, as the server counted them.
  const [readingTotal, setReadingTotal] = useState(0);
  // Failed files past the first few fold away until asked for.
  const [allFailed, setAllFailed] = useState(false);
  const lastDismiss = useRef(0);
  const [stoppedAsking, setStoppedAsking] = useState(false);
  const [uploadError, setUploadError] = useState<string | null>(null);
  const [ownPassword, setOwnPassword] = useState(false);
  const [ownRecovery, setOwnRecovery] = useState(false);
  // Set after a sign-in with a recovery code: how many are left.
  const [usedRecovery, setUsedRecovery] = useState<number | null>(null);
  const [detail, setDetail] = useState<CaseDetail | null>(null);
  // undefined while the session is being checked, null when signed out.
  const [user, setUser] = useState<User | null | undefined>(undefined);
  // How long the session may sit idle, from the server, and why the sign-in
  // form is showing when the person did not ask to sign out.
  const [idleSeconds, setIdleSeconds] = useState(900);
  const [notice, setNotice] = useState<string | null>(null);
  const lastActivity = useRef(Date.now());
  const lastContact = useRef(Date.now());
  // Which screen is showing. It follows the role at sign-in and can be
  // switched. What a role may change is enforced by the server either way.
  const [screen, setScreen] = useState<"adjuster" | "clinical" | "handoff">("clinical");
  // The medication to show once a packet opened from "My prescriptions" loads.
  const wanted = useRef<string | null>(null);
  const [answered, setAnswered] = useState(0);
  // Home is the first thing after sign-in: this person's work and every
  // packet by patient, doctor and insurer. A packet opens only when chosen,
  // so the access log records what a person asked to see.
  const [view, setView] = useState<Route["view"]>("home");
  const [page, setPage] = useState(1);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [selectedField, setSelectedField] = useState<FieldKey | null>(null);
  const [snippet, setSnippet] = useState("");
  const [jump, setJump] = useState(0);
  const [rects, setRects] = useState<Rect[]>([]);
  // Why the open packet could not be loaded, and why the list could not.
  // They are kept apart: a packet that fails never blanks the counts on Home.
  const [error, setError] = useState<string | null>(null);
  const [listError, setListError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  // The search box and the filter over the list of packets.
  const [query, setQuery] = useState("");
  const [show, setShow] = useState<PacketStatus | "all">("all");
  const help = useRef<HTMLDialogElement>(null);
  const narrow = useNarrow();
  // On a phone a patient's packets show in full. Only a long list folds
  // behind one button, so the values are not pushed far down.
  const [listOpen, setListOpen] = useState(false);
  // The case on screen now. A save that returns after the reviewer switched
  // cases must not replace the new case with the old one.
  const currentCase = useRef<string | null>(null);
  currentCase.current = caseId;

  // The server ended the session: idle too long, or ended by an operator.
  function signedOutByServer() {
    setNotice("Your session ended. Sign in to continue.");
    clearSession();
  }

  function fail(err: Error) {
    if (err instanceof SignedOutError) signedOutByServer();
    else setError(err.message || "The service is not answering.");
  }

  useEffect(() => {
    fetchMe()
      .then(signedIn)
      .catch((err: Error) => {
        setUser(null);
        if (!(err instanceof SignedOutError)) setError(err.message);
      });
  }, []);

  useEffect(() => {
    if (!user) return;
    setLoading(true);
    setListError(null);
    fetchCases()
      .then((rows) => {
        // Sorted once, so the list does not move under you while you work.
        setCases(worklist(rows));
      })
      .catch((err: Error) => {
        if (err instanceof SignedOutError) signedOutByServer();
        else setListError(err.message || "The service is not answering.");
      })
      .finally(() => setLoading(false));
  }, [user]);

  const canUpload = Boolean(user?.permissions.includes("upload"));
  const reading = anyReading(waiting);
  const failedRows = waiting.filter((item) => item.status === "failed");
  const readingRows = waiting.filter((item) => item.status === "reading");
  const readingNow = readingCount(waiting, readingTotal);
  // With a few files the names fit. With many, the count says it.
  const readingNamed = readingNow === readingRows.length;
  const failedHidden = failedNotShown(waiting, moreWaiting, readingNow);

  // Files sent earlier, by this person or a colleague, that are not cases yet.
  useEffect(() => {
    if (!canUpload) {
      setWaiting([]);
      setMoreWaiting(0);
      setReadingTotal(0);
      return;
    }
    fetchUploads()
      .then((now) => {
        setWaiting(now.uploads);
        setMoreWaiting(now.more);
        setReadingTotal(now.reading ?? 0);
      })
      .catch(() => {});
  }, [canUpload, user?.username]);

  // While a file is being read, ask how it is going. Nobody has to wait on
  // this: the rest of the screen stays in use, and a file that is ready
  // joins the list where it is. The asking stops after the limit.
  useEffect(() => {
    if (!reading) return;
    let over = false;
    let timer = 0;
    let before = waiting;
    let waited = 0;
    const ask = (asked: number) => {
      const delay = nextDelay(asked);
      timer = window.setTimeout(async () => {
        waited += delay;
        try {
          const answer = await fetchUploads();
          const now = answer.uploads;
          if (over) return;
          setMoreWaiting(answer.more);
          setReadingTotal(answer.reading ?? 0);
          if (finished(before, now).length) setCases(worklist(await fetchCases()));
          if (over) return;
          before = now;
          setWaiting(now);
          if (!anyReading(now)) return;
        } catch (err) {
          if (over) return;
          if (err instanceof SignedOutError) return signedOutByServer();
        }
        if (waited >= ASK_LIMIT_MS) setStoppedAsking(true);
        else ask(asked + 1);
      }, delay);
    };
    setStoppedAsking(false);
    ask(0);
    return () => {
      over = true;
      window.clearTimeout(timer);
    };
    // Starts when the first file is sent and again for each file added.
  }, [reading, waiting.filter((item) => item.status === "reading").length]);

  async function dismiss(item: UploadStatus) {
    // Removing one moves the next file under the pointer. A quick second
    // click must not remove a file nobody has read about.
    const now = Date.now();
    if (now - lastDismiss.current < 700) return;
    lastDismiss.current = now;
    setWaiting((rows) => rows.filter((row) => row.case_id !== item.case_id));
    // The button that was pressed is gone. Focus moves to the next one above
    // the list, or to the first packet, so a keyboard keeps its place.
    window.requestAnimationFrame(() => {
      document
        .querySelector<HTMLElement>(".waiting-list button, .topbar .new-record input")
        ?.focus();
    });
    try {
      await dismissUpload(item.case_id);
    } catch (err) {
      if (err instanceof SignedOutError) return signedOutByServer();
      // Not removed on the server: show the list as the server has it.
      try {
        const now = await fetchUploads();
        setWaiting(now.uploads);
        setMoreWaiting(now.more);
        setReadingTotal(now.reading ?? 0);
      } catch {
        // The next load of the page shows it again.
      }
    }
  }

  // Change the case and the page in one update. The next case may have fewer
  // pages, and the old page number must not be requested for it.
  async function addFile(file: File | undefined) {
    if (!file) return;
    setUploadError(null);
    setUploading(file.name);
    try {
      // The server answers as soon as the file is stored, then reads it.
      // The file shows in the list as being read, and the person moves on.
      const added = await uploadFile(file);
      setWaiting((rows) => [...rows.filter((row) => row.case_id !== added.case_id), added]);
    } catch (err) {
      if (err instanceof SignedOutError) signedOutByServer();
      else setUploadError(err instanceof Error ? err.message : "The file could not be added");
    } finally {
      setUploading(null);
    }
  }

  // The tab says which screen this is. Never the patient or the packet.
  useEffect(() => {
    const screenName = !user
      ? "Sign in"
      : view === "packet"
        ? "Packet"
        : view === "profile"
          ? "My profile"
          : view === "find"
            ? "Packets"
            : "Home";
    document.title = `${screenName} · MedExtract review`;
  }, [user, view]);

  // Show what an address names. The address itself is not changed here.
  function showRoute(route: Route) {
    setListOpen(false);
    setView(route.view);
    if (route.view !== "packet" || route.caseId === currentCase.current) return;
    setError(null);
    setDetail(null);
    setPage(1);
    setSnippet("");
    setSelectedId(null);
    setCaseId(route.caseId);
  }

  // Go to a screen and give it its address, so Back returns to the screen
  // before and the address can be sent to a colleague.
  function go(route: Route) {
    const hash = routeHash(route);
    if (window.location.hash !== hash) window.history.pushState(null, "", hash);
    showRoute(route);
  }

  function openCase(next: string) {
    go({ view: "packet", caseId: next });
  }

  // Back, Forward, and an address typed or pasted while the app is open.
  useEffect(() => {
    if (!user) return;
    const follow = () => showRoute(parseRoute(window.location.hash));
    window.addEventListener("popstate", follow);
    window.addEventListener("hashchange", follow);
    return () => {
      window.removeEventListener("popstate", follow);
      window.removeEventListener("hashchange", follow);
    };
  }, [user]);

  function signedIn(session: SignedIn) {
    const next = session.user;
    lastActivity.current = Date.now();
    lastContact.current = Date.now();
    setIdleSeconds(session.idle_seconds || 900);
    setNotice(null);
    setUsedRecovery(session.recovery_codes_left ?? null);
    setOwnRecovery(false);
    setUser(next);
    // A link to a packet opens that packet once the person has signed in.
    showRoute(parseRoute(window.location.hash));
    setScreen(next.role === "adjuster" ? "adjuster" : "clinical");
  }

  // Nothing of a case stays on screen once nobody is signed in.
  function clearSession() {
    setUser(null);
    setDetail(null);
    setCases([]);
    setCaseId(null);
    setQuery("");
    setShow("all");
    // The next person to sign in on this screen starts at Home, not on the
    // packet the last person had open.
    window.history.replaceState(null, "", routeHash({ view: "home" }));
  }

  async function route(status: "clinical_review" | "ready", note: string) {
    if (!caseId) return;
    applySaved(caseId, await postRoute(caseId, status, note));
  }

  async function signOut() {
    await logout();
    setNotice(null);
    clearSession();
  }

  // Sign out a screen nobody is using, and tell the server about activity
  // that sends no request of its own, such as reading and scrolling.
  useEffect(() => {
    if (!user) return;
    const touch = () => {
      lastActivity.current = Date.now();
    };
    const events = ["pointerdown", "keydown", "wheel", "touchstart"] as const;
    events.forEach((name) => window.addEventListener(name, touch, { passive: true }));
    const timer = window.setInterval(() => {
      const step = idleStep(Date.now(), lastActivity.current, lastContact.current, idleSeconds);
      if (step === "sign-out") {
        setNotice(idleNotice(idleSeconds));
        clearSession();
        logout("idle").catch(() => undefined);
      } else if (step === "keep-alive") {
        lastContact.current = Date.now();
        fetchMe().catch((err: Error) => {
          if (err instanceof SignedOutError) signedOutByServer();
        });
      }
    }, 5000);
    return () => {
      events.forEach((name) => window.removeEventListener(name, touch));
      window.clearInterval(timer);
    };
  }, [user, idleSeconds]);

  useEffect(() => {
    if (!caseId || !user) return;
    let cancel = false;
    setError(null);
    setRects([]);
    setSnippet("");
    fetchCase(caseId)
      .then((next) => {
        if (cancel) return;
        setDetail(next);
        // A packet opens on its first page with nothing highlighted. Only a
        // packet opened from one prescription turns to that prescription.
        const asked = next.extraction.medications.find((item) => item.id === wanted.current);
        wanted.current = null;
        setPage(asked?.prescriber.page || asked?.source_page || 1);
        setSelectedId(asked?.id || null);
        setSelectedField(asked ? "prescriber" : null);
        setSnippet(asked ? asked.prescriber.source_text || asked.source_text || "" : "");
      })
      .catch((err: Error) => {
        if (!cancel) fail(err);
      });
    return () => {
      cancel = true;
    };
  }, [caseId, user]);

  useEffect(() => {
    if (!caseId || !snippet) {
      setRects([]);
      return;
    }
    setRects([]);
    let cancel = false;
    locate(caseId, page, snippet)
      .then((found) => {
        if (cancel) return;
        setRects(found.rects);
      })
      .catch(() => {
        if (cancel) return;
        setRects([]);
      });
    return () => {
      cancel = true;
    };
  }, [caseId, page, snippet]);

  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      if (!detail) return;
      const target = event.target as HTMLElement | null;
      // Typing in a box, or holding Ctrl, Alt or Cmd, is never a shortcut.
      if (target && (["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName) || target.isContentEditable)) return;
      if (event.ctrlKey || event.metaKey || event.altKey) return;
      if (event.key === "?") {
        event.preventDefault();
        if (help.current?.open) help.current.close();
        else help.current?.showModal();
        return;
      }
      // Nothing else runs under an open dialog, or off the packet screen.
      if (document.querySelector("dialog[open]") || view !== "packet") return;
      if (event.key === "ArrowLeft" || event.key === "[") setPage((current) => Math.max(1, current - 1));
      if (event.key === "ArrowRight" || event.key === "]") {
        setPage((current) => Math.min(detail.extraction.page_count, current + 1));
      }
      const step = event.key.toLowerCase() === "j" ? 1 : event.key.toLowerCase() === "k" ? -1 : 0;
      if (step !== 0) {
        const to = stepMedication(attentionFirst(detail.extraction.medications), selectedId, step);
        if (!to) return;
        focus(to, "medication_name", false);
        // After the card is marked as selected, bring it into view.
        window.setTimeout(() => {
          document
            .querySelector(".med-card.selected")
            ?.scrollIntoView({ block: "nearest", behavior: scrollStyle() });
        }, 0);
      }
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [detail, selectedId, view]);

  // scroll is false when a value is opened for typing, so the box stays in view.
  function focus(medication: Medication, field: FieldKey, scroll = true) {
    const cell = medication[field];
    setSelectedId(medication.id);
    setSelectedField(field);
    setSnippet(cell.source_text || medication.source_text || "");
    if (scroll) setJump((value) => value + 1);
    if (cell.page) setPage(cell.page);
    else if (medication.source_page) setPage(medication.source_page);
  }

  function focusEvidence(evidence: Evidence) {
    if (!evidence.page) return;
    setSelectedId(evidence.medication_id);
    setSelectedField(evidence.medication_id ? "medication_name" : null);
    setSnippet(evidence.source_text);
    setJump((value) => value + 1);
    setPage(evidence.page);
  }

  async function decide(
    medicationId: string,
    field: FieldKey,
    action: DecisionAction,
    value?: string,
  ) {
    await decideMany([{ medication_id: medicationId, field, action, value }]);
  }

  // One request per value, in order, through the same endpoint a single
  // decision uses, so the same sign-in and role checks apply. If one fails,
  // the ones already saved still show.
  async function historyCheck(key: string, action: "confirm" | "reopen") {
    if (!caseId) return;
    applySaved(caseId, await postHistoryCheck(caseId, key, action));
  }

  async function choosePatientName(action: "set" | "undo", name?: string, also: string[] = []) {
    if (!caseId) return;
    applySaved(caseId, await postPatientName(caseId, action, name, also));
    if (also.length > 0) {
      // Other packets changed too. Their lines come from the server.
      try {
        const rows = await fetchCases();
        const byId = new Map(rows.map((row) => [row.case_id, row]));
        setCases((current) => current.map((row) => byId.get(row.case_id) || row));
      } catch {
        // The list catches up the next time it loads.
      }
    }
  }

  async function changePatientRecord(
    action: PatientRecordAction,
    target?: { other?: string; change?: string },
  ) {
    if (!caseId) return;
    applySaved(caseId, await postPatientRecord(caseId, action, target));
    // Other packets changed record too. Their lines come from the server.
    try {
      const rows = await fetchCases();
      setCases(rows);
    } catch {
      // The list catches up the next time it loads.
    }
  }

  async function clearWarning(key: string, action: "clear" | "restore", reason?: string) {
    if (!caseId) return;
    applySaved(caseId, await postWarning(caseId, key, action, reason));
  }

  async function sendOut(destination: OutboundDestination) {
    if (!caseId) return;
    const failed = destination.last?.status === "failed" ? destination.last.id : undefined;
    // A try the other side refused comes back as the case too, with the
    // reason in its send log, so the screen shows it where the status is.
    applySaved(caseId, await postSend(caseId, destination.id, failed));
  }

  async function signOff(action: "sign" | "withdraw", note?: string) {
    if (!caseId) return;
    applySaved(caseId, await postSignOff(caseId, action, note));
  }

  async function answerPrescription(
    target: string,
    medicationId: string,
    action: "confirm" | "dispute" | "reopen",
    note?: string,
  ) {
    applySaved(target, await postPrescription(target, medicationId, action, note));
    setAnswered((count) => count + 1);
  }

  // A doctor writes a new order on the open packet. The answer is the
  // warnings to read first, or null once the order is saved.
  async function writeOrder(draft: OrderDraft, confirm: boolean): Promise<OrderWarning[] | null> {
    if (!caseId) return null;
    const answer = await postOrder(caseId, draft, confirm);
    if (!answer.saved) return answer.warnings;
    applySaved(caseId, answer);
    setSelectedId(answer.medication_id);
    setSelectedField(null);
    setAnswered((count) => count + 1);
    return null;
  }

  async function cancelOrder(medicationId: string, reason: string) {
    if (!caseId) return;
    applySaved(caseId, await postCancelOrder(caseId, medicationId, reason));
    setAnswered((count) => count + 1);
  }

  async function priorAuth(
    medicationId: string,
    action: "prepare" | "withdraw",
    draft?: PriorAuthDraft,
  ) {
    if (!caseId) return;
    applySaved(caseId, await postPriorAuth(caseId, medicationId, action, draft));
  }

  // Open one of the doctor's own orders on its page.
  function openPrescription(row: MyPrescription) {
    setScreen("clinical");
    if (row.case_id === caseId && detail) {
      go({ view: "packet", caseId: row.case_id });
      const medication = detail.extraction.medications.find((item) => item.id === row.medication_id);
      if (medication) focus(medication, "prescriber");
      return;
    }
    wanted.current = row.medication_id;
    openCase(row.case_id);
  }

  async function decideMany(decisions: Decision[]) {
    if (!caseId) return;
    const target = caseId;
    let saved: CaseDetail | null = null;
    try {
      for (const decision of decisions) {
        saved = await postDecision(target, decision);
      }
    } finally {
      if (saved) applySaved(target, saved);
    }
  }

  function openNext() {
    const next = nextCase(cases, caseId);
    if (next) openCase(next.case_id);
  }

  async function reset() {
    if (!caseId) return;
    applySaved(caseId, await resetCase(caseId));
  }

  function applySaved(savedCase: string, next: CaseDetail) {
    setCases((rows) =>
      rows.map((row) =>
        row.case_id === savedCase
          ? {
              ...row,
              medication_count: next.extraction.medications.length,
              needs_review: next.extraction.medications.filter((item) => item.review_required).length,
              flagged_values: next.extraction.medications.reduce(
                (sum, item) => sum + FIELD_KEYS.filter((field) => item[field].review_required).length,
                0,
              ),
              rule_flags: next.findings.flag_count,
              unconfirmed: next.extraction.medications.reduce(
                (sum, item) =>
                  sum + FIELD_KEYS.filter((field) => item[field].human_status === "pending").length,
                0,
              ),
              route: next.route.status,
              insurance: {
                ...row.insurance,
                ready: next.people.insurance.ready,
                held: next.people.insurance.held,
                complete: next.people.insurance.complete,
              },
              pharmacy: next.people.pharmacy,
              patient: {
                ...row.patient,
                key: next.people.patient.key,
                name: next.people.patient.name?.value ?? null,
                check: next.patient_name.status === "check",
                decided: next.patient_name.status === "decided",
                read: next.patient_name.read?.value ?? null,
              },
              doctors: next.people.doctors.map((doctor) => ({
                key: doctor.key,
                name: doctor.name,
                requesting: doctor.requesting,
                medication_count: doctor.medication_ids.length,
                needs_review: doctor.needs_review,
              })),
            }
          : row,
      ),
    );
    if (currentCase.current === savedCase) setDetail(next);
  }

  const pageMeta = detail?.extraction.pages.find((item) => item.page === page);
  // A fresh image URL for every look at a page, so the browser asks the server
  // each time and the view reaches the access log.
  const viewStamp = useMemo(() => `${Date.now()}`, [caseId, page, user?.username]);

  if (user === undefined) return <div className="login" />;
  if (user === null) return <Login onSignedIn={signedIn} notice={notice} />;
  const canReview = user.permissions.includes("review");
  // The side panel of a packet: every packet of the same patient.
  const samePatient = patientPackets(cases, caseId);
  const longList = narrow && samePatient.length > FOLD_OVER;
  const folded = longList && !listOpen;
  const goHome = () => go({ view: "home" });
  // The patient record of the open packet. When another record may be the
  // same person, that question comes before the list of packets.
  const recordPanel = detail?.patient_record ? (
    <PatientRecord
      key={`record-${detail.extraction.case_id}`}
      view={detail.patient_record}
      hasName={Boolean(detail.people.patient.name)}
      onChange={changePatientRecord}
    />
  ) : null;
  const recordFirst = Boolean(
    detail?.patient_record?.can_change && detail.patient_record.suggestions.length > 0,
  );

  // The screens a packet can be read on. They sit at the top of the column
  // they switch, so the page column starts with the patient.
  const screenTabs = (
    <div className="screens" role="tablist" aria-label="Screen">
      {(
        [
          ["adjuster", "Adjuster"],
          ["clinical", "Clinical reviewer"],
          ["handoff", "Insurance and pharmacy"],
        ] as const
      ).map(([id, label]) => (
        <button
          key={id}
          type="button"
          role="tab"
          aria-selected={screen === id}
          className={screen === id ? "active" : ""}
          onClick={() => setScreen(id)}
        >
          {label}
        </button>
      ))}
    </div>
  );

  // The patient heading with its strip, and the column of values. On a wide
  // screen the heading tops the page column and the values sit beside the
  // page. On a phone they come before the page, in that order, so the
  // patient and the first thing to check are on the first screen.
  const patientTop = detail ? (
          <Connections
            people={detail.people}
            medicationIds={detail.extraction.medications.map((item) => item.id)}
            nameToCheck={detail.patient_name.status === "check"}
            nameAbove={narrow && Boolean(detail.people.patient.name)}
            onEvidence={focusEvidence}
            onInsurance={() => setScreen("handoff")}
            share={<ShareLink key={`share-${detail.extraction.case_id}`} caseId={detail.extraction.case_id} />}
          >
            <PatientName
              key={detail.extraction.case_id}
              view={detail.patient_name}
              canReview={canReview}
              onChoose={choosePatientName}
              onEvidence={focusEvidence}
            />
          </Connections>
        ) : (
          <h2 className="packet-loading">{error ? "This packet is not open" : "Opening the packet…"}</h2>
        );
  const column = detail && screen === "adjuster" ? (
        <AdjusterColumn
          key={caseId}
          detail={detail}
          canRoute={user.permissions.includes("route")}
          selectedId={selectedId}
          onFocus={focus}
          onEvidence={focusEvidence}
          onRoute={route}
          tabs={screenTabs}
        />
      ) : detail && screen === "handoff" ? (
        <HandoffColumn
          detail={detail}
          selectedId={selectedId}
          onFocus={focus}
          tabs={screenTabs}
          onSend={sendOut}
        />
      ) : detail ? (
        <ReviewColumn
          // Keyed on the packet that is loaded, not the one being fetched, so
          // the column starts fresh only once the new packet's data is here.
          key={detail.extraction.case_id}
          detail={detail}
          selectedId={selectedId}
          selectedField={selectedField}
          next={nextCase(cases, caseId)}
          onFocus={focus}
          onEvidence={focusEvidence}
          canReview={canReview}
          onDecide={decide}
          onDecideMany={decideMany}
          onHistoryCheck={historyCheck}
          onClear={user.permissions.includes("clear_warning") ? clearWarning : undefined}
          onSignOff={user.permissions.includes("sign_off") ? signOff : undefined}
          onPrescription={
            user.permissions.includes("own_prescriptions")
              ? (medicationId, action, note) =>
                  answerPrescription(detail.extraction.case_id, medicationId, action, note)
              : undefined
          }
          onWriteOrder={user.permissions.includes("write_order") ? writeOrder : undefined}
          onCancelOrder={user.permissions.includes("write_order") ? cancelOrder : undefined}
          onPriorAuth={user.permissions.includes("prior_auth") ? priorAuth : undefined}
          onNext={openNext}
          onReset={reset}
          tabs={screenTabs}
        />
      ) : (
        <aside className="review" />
      );

  return (
    <div className="app">
      <a className="skip-link" href="#work">
        {view === "packet" ? "Skip to the packet" : "Skip to the main part"}
      </a>
      <p className="practice-bar" role="note">
        Practice data only. Every patient here is made up. Not a medical device and not for real
        patient files.
      </p>
      <dialog ref={help} className="log-dialog keys-dialog" aria-label="Keyboard shortcuts">
        <div className="med-head">
          <h3>Keyboard shortcuts</h3>
          <button type="button" className="btn" onClick={() => help.current?.close()}>
            Close
          </button>
        </div>
        <p className="findings-note">
          They work on a packet whenever you are not typing in a box. No shortcut confirms or
          changes a value.
        </p>
        <dl className="keys">
          {SHORTCUTS.map((item) => (
            <div key={item.keys}>
              <dt>{item.keys}</dt>
              <dd>{item.does}</dd>
            </div>
          ))}
        </dl>
      </dialog>
      <header className="topbar">
        <div className="brand">
          <div className="mark" aria-hidden="true">Rx</div>
          <h1>MedExtract</h1>
        </div>
        <nav className="top-nav" aria-label="Main">
          <button
            type="button"
            className={view === "home" ? "active" : ""}
            aria-current={view === "home" ? "page" : undefined}
            onClick={goHome}
          >
            Home
          </button>
          <button
            type="button"
            className={view === "find" ? "active" : ""}
            aria-current={view === "find" ? "page" : undefined}
            onClick={() => go({ view: "find" })}
          >
            All packets
          </button>
        </nav>
        <label className="top-search">
          <span>Find a patient or packet</span>
          <input
            type="search"
            value={query}
            onChange={(event) => {
              setQuery(event.target.value);
              // Results show in the main area, whatever screen was open.
              if (view !== "find") go({ view: "find" });
            }}
          />
        </label>
        {canUpload ? (
          <label className={uploading ? "new-record busy" : "new-record"}>
            <input
              type="file"
              accept=".pdf,.png,.jpg,.jpeg,.tif,.tiff"
              disabled={uploading !== null}
              onChange={(event) => {
                void addFile(event.target.files?.[0]);
                event.target.value = "";
              }}
            />
            {uploading ? `Sending ${uploading}…` : "+ New record"}
          </label>
        ) : null}
        <UserMenu
          user={user}
          onProfile={() => go({ view: "profile" })}
          onPassword={() => setOwnPassword(true)}
          onRecovery={() => setOwnRecovery(true)}
          onSignOut={signOut}
        />
      </header>
      {uploadError ? (
        <p className="upload-error" role="alert">
          The file was not added. {uploadError}
        </p>
      ) : null}
      {/* Files that are not packets yet sit under the top bar on every
          screen: what needs a person first, then one block for everything
          still being read. */}
      {waiting.length > 0 ? (
        <section className="waiting-list" aria-label="Files added, not in the list yet">
          {(allFailed ? failedRows : failedRows.slice(0, FAILED_SHOWN)).map((item) => (
            <div key={item.case_id} className="waiting failed" role="alert">
              <em className="set-tag">Not read</em>
              <strong>{item.name || item.file || item.case_id}</strong>
              <span>{uploadLine(item)}</span>
              <button type="button" onClick={() => void dismiss(item)}>
                Remove from list
              </button>
            </div>
          ))}
          {failedRows.length > FAILED_SHOWN ? (
            <button
              type="button"
              className="waiting-fold"
              aria-expanded={allFailed}
              onClick={() => setAllFailed((open) => !open)}
            >
              {allFailed ? "Show fewer" : `Show all ${failedRows.length} files not read`}
            </button>
          ) : null}
          {allFailed && failedHidden > 0 ? (
            <p className="waiting-note">
              {failedHidden === 1
                ? "1 more file was not read."
                : `${failedHidden.toLocaleString("en-US")} more files were not read.`}
            </p>
          ) : null}
          {readingNow > 0 ? (
            // Names are announced once. A count that changes every few
            // seconds is not read out again and again.
            <div className="waiting" role={readingNamed ? "status" : undefined}>
              <strong>{readingTitle(readingNow)}</strong>
              {readingNamed ? (
                <ul>
                  {readingRows.map((item) => (
                    <li key={item.case_id}>{item.name || item.file || item.case_id}</li>
                  ))}
                </ul>
              ) : null}
              <span>{readingLine(readingNow, stoppedAsking)}</span>
            </div>
          ) : null}
        </section>
      ) : null}

      {view !== "packet" ? (
        <main className="stage wide" id="work" tabIndex={-1}>
          {listError ? (
            <div className="banner bad" role="alert">
              The list could not be loaded. {listError} What you saved earlier is not affected.
            </div>
          ) : null}
          {usedRecovery !== null ? (
          <div className="banner used-recovery" role="status">
            <span>{usedRecoveryLine(usedRecovery)}</span>
            <button type="button" className="btn" onClick={() => setUsedRecovery(null)}>
              OK
            </button>
          </div>
        ) : null}
        {ownPassword ? <OwnPassword onClose={() => setOwnPassword(false)} /> : null}
        {ownRecovery ? <RecoveryCodes onClose={() => setOwnRecovery(false)} /> : null}
          {view === "profile" ? (
            <Profile
              user={user}
              cases={cases}
              idleSeconds={idleSeconds}
              onHome={goHome}
              onSignOut={signOut}
            />
          ) : view === "find" ? (
            <Find
              cases={cases}
              query={query}
              show={show}
              loading={loading}
              failed={Boolean(listError) && cases.length === 0}
              onShow={setShow}
              onClear={() => {
                setQuery("");
                setShow("all");
              }}
              onOpen={openCase}
            />
          ) : (
            <>
              {user.permissions.includes("access_log") ? <Backups alertOnly /> : null}
              <Home
                user={user}
                cases={cases}
                loading={loading}
                failed={Boolean(listError) && cases.length === 0}
                onOpen={openCase}
                ordersKey={`${user.username}-${answered}`}
                onOpenOrder={openPrescription}
                onAnswerOrder={answerPrescription}
              />
              {user.permissions.includes("access_log") ? <AccessLog refreshKey="home" me={user.username} /> : null}
            </>
          )}
        </main>
      ) : (
      <div className="workspace">
      {detail?.people.patient.name ? (
        <p className="patient-strip">
          <span>Patient</span>{" "}
          <strong role="heading" aria-level={2}>
            {detail.people.patient.name.value}
          </strong>
          {detail.patient_name.status === "check" ? <> (name to check)</> : null}
          {detail.people.patient.date_of_birth ? (
            <> · Born {plainWritten(detail.people.patient.date_of_birth.value)}</>
          ) : null}
        </p>
      ) : null}
      <div className="packet-band">{patientTop}</div>
      {/* Only this patient's packets. Every other packet is under All
          packets and the search box in the top bar. */}
      <aside className="sidebar" aria-label="This patient's packets">
        {longList ? (
          <button
            type="button"
            className="home-link switch"
            aria-expanded={listOpen}
            onClick={() => setListOpen((open) => !open)}
          >
            {listOpen ? "Hide this patient's packets" : `This patient's packets (${samePatient.length || 1})`}
          </button>
        ) : null}
        {recordFirst ? recordPanel : null}
        <div className="case-list" hidden={folded}>
          <h2>All packets for this patient</h2>
          {samePatient.length > 1 ? (
            <p className="case-count">
              {samePatient.length} packets. The one marked is open.
            </p>
          ) : null}
          {samePatient.map((item) => (
            <button
              key={item.case_id}
              type="button"
              className={item.case_id === caseId ? "active" : ""}
              aria-current={item.case_id === caseId ? "page" : undefined}
              onClick={() => openCase(item.case_id)}
            >
              <strong>{item.title}</strong>
              {item.case_id === caseId ? <em className="set-tag open">Open now</em> : null}
              {SET_LABELS[item.set] ? <em className="set-tag">{SET_LABELS[item.set]}</em> : null}
              <span>{listLine(item)}</span>
            </button>
          ))}
          {detail && !detail.people.patient.name ? (
            <p className="case-none">
              No patient name was read from this packet, so it was not matched to other packets.
            </p>
          ) : samePatient.length === 1 ? (
            <p className="case-none">This is the only packet for this patient.</p>
          ) : null}
        </div>
        {recordFirst ? null : recordPanel}
        <button type="button" className="keys-link" onClick={() => help.current?.showModal()}>
          Keyboard shortcuts <kbd>?</kbd>
        </button>
      </aside>
      {narrow ? column : null}
      <main className="stage" id="work" tabIndex={-1}>
        {error ? (
          <div className="banner bad" role="alert">
            This packet could not be loaded. {error} What you saved earlier is not affected.
          </div>
        ) : null}
        {detail?.review_stale ? (
          <div className="banner">
            This packet was processed again after you started. Choose Start over, at the bottom of
            the right-hand column, to load the new version. Your earlier changes stay in the change
            history.
          </div>
        ) : null}
        {loading ? <p>Loading packets…</p> : null}
        {detail && caseId && detail.assistant?.enabled ? (
          <AskPacket key={`ask-${detail.extraction.case_id}`} caseId={caseId} published={detail.assistant.published?.documents ?? 0} papers={detail.assistant.published?.papers ?? 0} onEvidence={focusEvidence} />
        ) : null}
        {detail && caseId ? (
          <PageView
            caseId={caseId}
            stamp={viewStamp}
            page={page}
            pageCount={detail.extraction.page_count}
            kind={pageMeta?.kind || "text"}
            copyOf={detail.packet.copies.find((item) => item.page === page)?.copy_of ?? null}
            rects={rects}
            cited={Boolean(selectedId)}
            snippet={snippet}
            jump={jump}
            onPage={setPage}
            label={detail.title}
          />
        ) : null}
        {detail && selectedId ? (
          <button
            type="button"
            className="back-to-list"
            onClick={() =>
              document
                .querySelector(".med-card.selected")
                ?.scrollIntoView({ block: "start", behavior: scrollStyle() })
            }
          >
            {narrow ? "↑" : "↓"} Back to the medications
          </button>
        ) : null}
        {usedRecovery !== null ? (
          <div className="banner used-recovery" role="status">
            <span>{usedRecoveryLine(usedRecovery)}</span>
            <button type="button" className="btn" onClick={() => setUsedRecovery(null)}>
              OK
            </button>
          </div>
        ) : null}
        {ownPassword ? <OwnPassword onClose={() => setOwnPassword(false)} /> : null}
        {ownRecovery ? <RecoveryCodes onClose={() => setOwnRecovery(false)} /> : null}
        {user.permissions.includes("access_log") ? <AccessLog refreshKey={`${caseId}-${page}`} me={user.username} /> : null}
        {detail?.extraction.warnings.length ? (
          <div className="banner">
            {detail.extraction.warnings.join(" ")}
          </div>
        ) : null}
      </main>

      {narrow ? null : column}
      </div>
      )}
    </div>
  );
}
