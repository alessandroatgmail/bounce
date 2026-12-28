"use client"; // serve solo con Next.js App Router, altrove viene ignorato

import { useEffect, useMemo, useRef, useState } from "react";
import "./AlloggioStep.css";

/* ------------------------------------------------------------------ */
/* Costanti e testi                                                    */
/* ------------------------------------------------------------------ */

// Chiavi di traduzione, non testo — il testo vero arriva da `t` (vedi prop
// AlloggioStep.t), così il componente parla sia italiano che inglese invece
// di avere le stringhe fisse in italiano.
export const GENDERS = [
  { id: "donna", labelKey: "festival.extras.genderFemale", hintKey: "festival.extras.alloggio.genderHintFemale" },
  { id: "uomo", labelKey: "festival.extras.genderMale", hintKey: "festival.extras.alloggio.genderHintMale" },
  { id: "altro", labelKey: "festival.extras.genderOther", hintKey: "festival.extras.alloggio.genderHintNeutral" },
  { id: "nd", labelKey: "festival.extras.genderPreferNotToSay", hintKey: "festival.extras.alloggio.genderHintNeutral" },
];

const ROOM_TYPES = {
  women: { id: "women", labelKey: "festival.extras.roomTypeFemale", hintKey: "festival.extras.alloggio.roomHintWomen" },
  men: { id: "men", labelKey: "festival.extras.roomTypeMale", hintKey: "festival.extras.alloggio.roomHintMen" },
  mixed: { id: "mixed", labelKey: "festival.extras.roomTypeMixed", hintKey: "festival.extras.alloggio.roomHintMixed" },
  friends: { id: "friends", labelKey: "festival.extras.roomTypeFriends", hintKey: "festival.extras.alloggio.roomHintFriends" },
};

/** Tipi di camera disponibili in base al genere del profilo. */
function roomTypesFor(gender) {
  if (gender === "donna") return [ROOM_TYPES.women, ROOM_TYPES.mixed, ROOM_TYPES.friends];
  if (gender === "uomo") return [ROOM_TYPES.men, ROOM_TYPES.mixed, ROOM_TYPES.friends];
  return [ROOM_TYPES.mixed, ROOM_TYPES.friends];
}

const MEAL_KEYS = [
  { dayKey: "festival.extras.alloggio.dayFriday", mealsKey: "festival.extras.alloggio.mealsLunchDinner", noteKey: "festival.extras.alloggio.noteNight" },
  { dayKey: "festival.extras.alloggio.daySaturday", mealsKey: "festival.extras.alloggio.mealsFull", noteKey: "festival.extras.alloggio.noteNight" },
  { dayKey: "festival.extras.alloggio.daySunday", mealsKey: "festival.extras.alloggio.mealsFull", noteKey: "festival.extras.alloggio.noteNight" },
  { dayKey: "festival.extras.alloggio.dayMonday", mealsKey: "festival.extras.alloggio.mealsBreakfast", noteKey: "festival.extras.alloggio.noteCheckout" },
];

const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

const amount = new Intl.NumberFormat("it-IT", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
/** Formato prezzo come nel design: €210,00 */
const euro = { format: (n) => `€${amount.format(n)}` };

/* ------------------------------------------------------------------ */
/* Componenti di base                                                  */
/* ------------------------------------------------------------------ */

/**
 * Gruppo di card selezionabili (radio button accessibili).
 * Normalmente le opzioni stanno tutte su un'unica riga da `columns` colonne.
 * Passando `rows` (array di array di opzioni) si può invece disporre le
 * opzioni su più righe, ciascuna con tante colonne quante le sue opzioni
 * (es. la camera con amici da sola in cima, le altre sotto).
 */
function ChoiceGroup({ name, legend, description, options, rows, value, onChange, columns = 2, children }) {
  const rowGroups = rows ?? [options];
  return (
    <fieldset className="alloggio__block">
      <legend className="alloggio__h2">{legend}</legend>
      {description && <p className="alloggio__muted alloggio__sub">{description}</p>}
      {rowGroups.map((rowOptions, i) => (
        <div key={i} className={`alloggio__choices alloggio__choices--${rows ? rowOptions.length : columns}`}>
          {rowOptions.map((opt) => (
            <label key={opt.id} className="choice">
              <input
                type="radio"
                className="choice__input"
                name={name}
                value={opt.id}
                checked={value === opt.id}
                onChange={() => onChange(opt.id)}
              />
              <span className="choice__dot" aria-hidden="true" />
              <span className="choice__text">
                <span className="choice__title">{opt.label}</span>
                {opt.hint && <span className="choice__hint">{opt.hint}</span>}
                {opt.price != null && <span className="choice__price">{euro.format(opt.price)}</span>}
              </span>
            </label>
          ))}
        </div>
      ))}
      {children}
    </fieldset>
  );
}

function SectionHeader({ stepLabel, t }) {
  return (
    <header className="alloggio__header">
      {stepLabel && <p className="alloggio__step">{stepLabel}</p>}
      <h1 className="alloggio__h1">{t("festival.extras.accommodation")}</h1>
      <p className="alloggio__lead">{t("festival.extras.alloggio.lead")}</p>
    </header>
  );
}

/* ------------------------------------------------------------------ */
/* Popup genere                                                        */
/* ------------------------------------------------------------------ */

/**
 * Si apre quando l'utente sceglie "Sì, prenoto l'alloggio" senza aver
 * indicato il genere, oppure cliccando "Modifica". Il click su
 * un'opzione vale come conferma.
 */
export function GenderModal({ open, onSelect, onClose, variant = "booking", t }) {
  const isInvite = variant === "invite";
  const dialogRef = useRef(null);

  useEffect(() => {
    if (!open) return undefined;
    const previouslyFocused = document.activeElement;
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    dialogRef.current?.querySelector("button")?.focus();

    const onKey = (e) => {
      if (e.key === "Escape") onClose();
      if (e.key === "Tab" && dialogRef.current) {
        const items = dialogRef.current.querySelectorAll("button");
        const first = items[0];
        const last = items[items.length - 1];
        if (e.shiftKey && document.activeElement === first) {
          e.preventDefault();
          last.focus();
        } else if (!e.shiftKey && document.activeElement === last) {
          e.preventDefault();
          first.focus();
        }
      }
    };
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("keydown", onKey);
      document.body.style.overflow = prevOverflow;
      previouslyFocused?.focus?.();
    };
  }, [open, onClose]);

  if (!open) return null;

  return (
    <div className="gmodal__backdrop" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div
        ref={dialogRef}
        className="gmodal"
        role="dialog"
        aria-modal="true"
        aria-labelledby="gmodal-title"
        aria-describedby="gmodal-desc"
      >
        <div className="gmodal__top">
          <div>
            <h2 id="gmodal-title" className="gmodal__title">{t("festival.extras.alloggio.genderModalTitle")}</h2>
            <p id="gmodal-desc" className="gmodal__desc">
              {isInvite
                ? t("festival.extras.alloggio.genderModalDescInvite")
                : t("festival.extras.alloggio.genderModalDescBooking")}
            </p>
          </div>
          <button type="button" className="gmodal__close" aria-label={t("common.close")} onClick={onClose}>
            <svg aria-hidden="true" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round">
              <path d="M6 6l12 12M18 6L6 18" />
            </svg>
          </button>
        </div>

        <div className="alloggio__note alloggio__note--warm">
          {isInvite ? (
            <>
              <p className="alloggio__note-title">{t("festival.extras.alloggio.genderNoteTitleInvite")}</p>
              <p>{t("festival.extras.alloggio.genderNoteBodyInvite")}</p>
            </>
          ) : (
            <>
              <p className="alloggio__note-title">{t("festival.extras.alloggio.genderNoteTitleBooking")}</p>
              <p>{t("festival.extras.alloggio.genderNoteBodyBooking")}</p>
            </>
          )}
        </div>

        <div className="gmodal__options">
          {GENDERS.map((g) => (
            <button key={g.id} type="button" className="gmodal__option" onClick={() => onSelect(g.id)}>
              <span className="gmodal__option-title">{t(g.labelKey)}</span>
              {!isInvite && <span className="gmodal__option-hint">{t(g.hintKey)}</span>}
            </button>
          ))}
        </div>
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* Variante: camera già prenotata da un amico                          */
/* ------------------------------------------------------------------ */

function InvitedView({ invitation, supportPhone, stepLabel, gender, onGenderChange, t }) {
  const { inviterName, room } = invitation;
  const initial = (inviterName || "?").trim().charAt(0).toUpperCase();
  const tel = supportPhone.replace(/[^\d+]/g, "");
  // Il genere serve anche qui: se qualcuno della camera non conferma, al suo
  // posto viene inserita un'altra persona. Niente più bottone "Conferma la
  // camera" separato da quello "Continua" del passo (stessa semplificazione
  // della vista normale) — l'invito è già accettato di suo, quindi il popup
  // si apre da solo quando il profilo non ha ancora un genere.
  const [modalOpen, setModalOpen] = useState(!gender);

  return (
    <section className="alloggio">
      <SectionHeader stepLabel={stepLabel} t={t} />

      <div className="alloggio__note alloggio__note--warm alloggio__invite">
        <span className="alloggio__avatar" aria-hidden="true">{initial}</span>
        <div>
          <p className="alloggio__note-title">
            {inviterName}{t("festival.extras.alloggio.invitedTitleSuffix")}
          </p>
          <p>{t("festival.extras.alloggio.invitedBody")}</p>
        </div>
      </div>

      <div className="alloggio__roomcard">
        <div>
          <h2 className="alloggio__h2">{room.name}{t("festival.extras.alloggio.roomFullBoardSuffix")}</h2>
          <p className="alloggio__muted">{t("festival.extras.alloggio.invitedRoomDesc")}</p>
        </div>
        <div className="alloggio__roomcard-price">
          <span className="alloggio__price">{euro.format(room.price)}</span>
        </div>
      </div>

      <div className="alloggio__footer">
        <p className="alloggio__muted">{t("festival.extras.alloggio.payAtEndNote")}</p>
      </div>

      <p className="alloggio__note alloggio__note--grey">
        {t("festival.extras.alloggio.declineInviteNote")}
        <a href={`tel:${tel}`} className="alloggio__strong-link">{supportPhone}</a>
      </p>

      <GenderModal
        open={modalOpen}
        variant="invite"
        t={t}
        onClose={() => setModalOpen(false)}
        onSelect={(g) => {
          onGenderChange(g);
          setModalOpen(false);
        }}
      />
    </section>
  );
}

/* ------------------------------------------------------------------ */
/* Componente principale                                               */
/* ------------------------------------------------------------------ */

/**
 * Passo "Alloggio" dell'iscrizione al festival.
 *
 * Props:
 * - rooms:          [{ id, name, description, capacity, price }]
 * - gender:         "donna" | "uomo" | "altro" | "nd" | null (dal profilo)
 * - onGenderChange: (gender) => void  — salva il genere nel profilo
 * - invitation:     null | { inviterName, room: { name, price } }
 * - supportPhone:   numero della segreteria (mostrato nella variante invito)
 * - stepLabel:      es. "Passo 2 di 3" (opzionale)
 * - t:              (key) => string — traduzioni (vedi LanguageContext)
 * - showValidation: true per mostrare gli errori sui campi email (il
 *                    chiamante lo attiva quando il proprio bottone "avanti"
 *                    trova dei campi mancanti/non validi)
 * - onChange:       (state) => void — chiamato a ogni scelta, non solo alla
 *                    fine: { book, roomId, roomType, roommateEmails }
 */
export default function AlloggioStep({
  rooms,
  gender: genderProp = null,
  onGenderChange = () => {},
  invitation = null,
  supportPhone = "+39 333 141 4892",
  stepLabel = null,
  t = (key) => key,
  showValidation = false,
  onChange = () => {},
}) {
  const [book, setBook] = useState(null); // "yes" | "no" | null
  const [gender, setGender] = useState(genderProp);
  const [modalOpen, setModalOpen] = useState(false);
  const [roomId, setRoomId] = useState(null);
  const [roomType, setRoomType] = useState(null);
  const [emails, setEmails] = useState([]);

  useEffect(() => setGender(genderProp), [genderProp]);

  const room = rooms.find((r) => r.id === roomId) || null;
  const mateCount = room ? Math.max(room.capacity - 1, 0) : 0;
  const types = useMemo(() => roomTypesFor(gender), [gender]);
  // La camera con amici va sempre per prima, da sola sulla sua riga; le
  // altre (camera di genere e/o mista) vanno sotto, sulla riga successiva.
  const friendsType = useMemo(() => types.find((rt) => rt.id === "friends") || null, [types]);
  const otherTypes = useMemo(() => types.filter((rt) => rt.id !== "friends"), [types]);

  // Il numero di campi email segue la capienza della camera.
  useEffect(() => {
    setEmails((prev) => Array.from({ length: mateCount }, (_, i) => prev[i] || ""));
  }, [mateCount]);

  // Se cambia il genere, il tipo di camera scelto potrebbe non essere più valido.
  useEffect(() => {
    if (roomType && !types.some((rt) => rt.id === roomType)) setRoomType(null);
  }, [types, roomType]);

  // Il chiamante tiene il proprio stato (per aggiornare es. le comunicazioni
  // legate alla camera) in sincrono con ogni scelta fatta qui, non solo con
  // la scelta finale — niente più bottone "Conferma" separato da quello
  // "Continua" del passo, che confondeva.  Le dipendenze sono valori
  // primitivi (non `room`/`rooms`) apposta: `rooms` arriva ricreato a ogni
  // render dal chiamante, e userebbe l'effetto in continuazione per niente.
  const needsType = room && room.capacity > 1;
  const isFriends = needsType && roomType === "friends";
  const roomIdForChange = room ? room.id : null;
  const roomCapacityForChange = room ? room.capacity : null;
  useEffect(() => {
    onChange({
      book,
      roomId: roomIdForChange,
      roomType: roomIdForChange == null ? null : (roomCapacityForChange > 1 ? roomType : "single"),
      roommateEmails: isFriends ? emails.map((e) => e.trim()) : [],
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [book, roomIdForChange, roomCapacityForChange, roomType, isFriends, emails]);

  if (invitation) {
    return (
      <InvitedView
        invitation={invitation}
        supportPhone={supportPhone}
        stepLabel={stepLabel}
        gender={gender}
        t={t}
        onGenderChange={(g) => {
          setGender(g);
          onGenderChange(g);
        }}
      />
    );
  }

  const handleBook = (value) => {
    setBook(value);
    if (value === "yes" && !gender) setModalOpen(true);
  };

  const handleGenderSelect = (g) => {
    setGender(g);
    onGenderChange(g);
    setModalOpen(false);
  };

  const handleModalClose = () => {
    setModalOpen(false);
    // Senza genere non si può proseguire con la prenotazione.
    if (!gender) setBook(null);
  };

  const genderLabelKey = GENDERS.find((g) => g.id === gender)?.labelKey;

  return (
    <section className="alloggio">
      <SectionHeader stepLabel={stepLabel} t={t} />

      <ChoiceGroup
        name="alloggio-book"
        legend={t("festival.extras.alloggio.bookQuestion")}
        value={book}
        onChange={handleBook}
        options={[
          { id: "yes", label: t("festival.extras.alloggio.bookYesLabel"), hint: t("festival.extras.alloggio.bookYesHint") },
          { id: "no", label: t("festival.extras.alloggio.bookNoLabel"), hint: t("festival.extras.alloggio.bookNoHint") },
        ]}
      />

      {book === "yes" && gender && (
        <>
          <ChoiceGroup
            name="alloggio-room"
            legend={t("festival.extras.alloggio.chooseRoomLegend")}
            description={t("festival.extras.alloggio.chooseRoomDescription")}
            value={roomId}
            onChange={setRoomId}
            columns={3}
            options={rooms.map((r) => ({ id: r.id, label: r.name, hint: r.description, price: r.price }))}
          >
            <div className="alloggio__meals">
              <p>
                <strong>{t("festival.extras.alloggio.mealsIncludeTitle")}</strong>
                {t("festival.extras.alloggio.mealsIncludeBody")}
              </p>
              <ul className="alloggio__meals-grid">
                {MEAL_KEYS.map((m) => (
                  <li key={m.dayKey} className="alloggio__meal">
                    <span className="alloggio__meal-day">{t(m.dayKey)}</span>
                    <span>{t(m.mealsKey)}</span>
                    <span className="alloggio__muted alloggio__small">{t(m.noteKey)}</span>
                  </li>
                ))}
              </ul>
              <p className="alloggio__muted alloggio__small">
                {t("festival.extras.alloggio.touristTaxNote")}
              </p>
            </div>
          </ChoiceGroup>

          {needsType && (
            <ChoiceGroup
              name="alloggio-type"
              legend={t("festival.extras.alloggio.roomTypeLegend")}
              value={roomType}
              onChange={setRoomType}
              rows={[
                friendsType ? [{ id: friendsType.id, label: t(friendsType.labelKey), hint: t(friendsType.hintKey) }] : [],
                otherTypes.map((rt) => ({ id: rt.id, label: t(rt.labelKey), hint: t(rt.hintKey) })),
              ].filter((row) => row.length > 0)}
            >
              <p className="alloggio__muted alloggio__small">
                {t("festival.extras.alloggio.genderBasedNotePrefix")}
                <strong className="alloggio__strong">{genderLabelKey && t(genderLabelKey)}</strong> ·{" "}
                <button type="button" className="alloggio__link" onClick={() => setModalOpen(true)}>
                  {t("common.edit")}
                </button>
              </p>
            </ChoiceGroup>
          )}

          {isFriends && (
            <div className="alloggio__block">
              <div className="alloggio__note alloggio__note--warm">
                <p className="alloggio__note-title">
                  {t("festival.extras.alloggio.friendsNoteTitle")}
                </p>
                <ol className="alloggio__steps">
                  <li>{t("festival.extras.alloggio.friendsStep1")}</li>
                  <li>{t("festival.extras.alloggio.friendsStep2")}</li>
                  <li>{t("festival.extras.alloggio.friendsStep3")}</li>
                </ol>
              </div>

              <div className="alloggio__titlegroup">
                <h2 className="alloggio__h2">{t("festival.extras.alloggio.roommatesTitle")}</h2>
                <p className="alloggio__muted">
                  {t("festival.extras.alloggio.roommatesDescPrefix")}
                  <strong className="alloggio__strong">{t("festival.extras.alloggio.roommatesDescBold")}</strong>
                  {t("festival.extras.alloggio.roommatesDescSuffix")}
                </p>
              </div>

              {emails.map((value, i) => {
                const id = `alloggio-mate-${i + 1}`;
                const invalid = showValidation && !EMAIL_RE.test(value.trim());
                return (
                  <div key={id} className="field">
                    <label htmlFor={id} className="field__label">
                      {t("festival.extras.roommateEmail")} {i + 1}
                    </label>
                    <input
                      id={id}
                      type="email"
                      inputMode="email"
                      autoComplete="off"
                      className={`field__input${invalid ? " field__input--error" : ""}`}
                      placeholder={t("festival.extras.alloggio.emailPlaceholderHint")}
                      value={value}
                      aria-invalid={invalid || undefined}
                      aria-describedby={invalid ? `${id}-err` : undefined}
                      onChange={(e) =>
                        setEmails((prev) => prev.map((v, j) => (j === i ? e.target.value : v)))
                      }
                    />
                    {invalid && (
                      <p id={`${id}-err`} className="field__error">
                        {t("festival.extras.alloggio.roommateEmailFieldError")}
                      </p>
                    )}
                  </div>
                );
              })}
            </div>
          )}
        </>
      )}

      <GenderModal open={modalOpen} onSelect={handleGenderSelect} onClose={handleModalClose} t={t} />
    </section>
  );
}
