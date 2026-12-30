import { accessToken } from './auth';

const BASE = '/api/v1';

export type DocumentStatus = 'wachtrij' | 'verwerken' | 'gereed' | 'fout';

export interface Kennisbank {
  id: string;
  naam: string;
  omschrijving: string;
  createdAt: string;
  aantalDocumenten: number;
  /** De gebruiker is de eigenaar; anders is de kennisbank met hem gedeeld. */
  eigen: boolean;
  ownerNaam: string | null;
  aantalLeden: number;
}

/** Wie een kennisbank ziet: de eigenaar en de leden met wie hij gedeeld is. */
export interface Lid {
  sub: string;
  email: string | null;
  naam: string | null;
  eigenaar: boolean;
  zelf: boolean;
}

export interface KbDocument {
  id: string;
  bestandsnaam: string;
  mime: string;
  grootte: number;
  status: DocumentStatus;
  foutmelding: string | null;
  aantalChunks: number;
  inzichtenStatus: DocumentStatus;
  inzichtenFoutmelding: string | null;
  aantalInzichten: number;
  inzichtenSectiesKlaar: number;
  inzichtenSectiesTotaal: number;
  createdAt: string;
}

/** Hoe ver de inzichten van een kennisbank zijn. */
export interface InzichtenStatus {
  aantalInzichten: number;
  documentenKlaar: number;
  documentenOnderweg: number;
  documentenMislukt: number;
  sectiesKlaar: number;
  sectiesTotaal: number;
}

export interface Bron {
  nummer: number;
  documentId: string;
  bestandsnaam: string;
  pagina: number | null;
  kopjes: string[];
  fragment: string;
}

export interface Inzicht {
  id: string;
  thema: string;
  soort: string;
  belang: number;
  tekst: string;
  bronnen: { chunkId: string; pagina: number | null; kopjes: string[]; fragment: string }[];
}

/** chat: de ene manier van vragen. dekking: antwoord over de bronnen van een eerder antwoord. vraag en inzichten komen alleen voor in oudere gesprekken. */
export type Modus = 'chat' | 'dekking' | 'vraag' | 'inzichten';

/** Welke documenten voor een antwoord bekeken zijn; elk document staat in precies één lijst. */
export interface Dekking {
  /** Het was een vraag over alle documenten. */
  alleDocumenten: boolean;
  bekeken: string[];
  mislukt: string[];
  overgeslagen: string[];
  nietVerwerkt: string[];
}

export interface Bericht {
  id: string;
  rol: 'user' | 'assistant';
  /** Wie de vraag stelde; in een gedeelde kennisbank kan dat iemand anders zijn. */
  auteurNaam: string | null;
  modus: Modus;
  inhoud: string;
  bronnen: Bron[];
  /** null bij vragen en bij antwoorden van voor de dekking bewaard werd. */
  dekking: Dekking | null;
  createdAt: string;
}

export interface Gesprek {
  id: string;
  kennisbankId: string;
  titel: string;
  createdAt: string;
  ownerNaam: string | null;
  /** De gebruiker begon het gesprek. */
  eigen: boolean;
}

export interface GesprekDetail extends Gesprek {
  berichten: Bericht[];
}

/** Een rij van een inventarisatie waar een antwoord naar verwijst; nummer staat ook in de tabel. */
export interface RijBron {
  nummer: number;
  naam: string;
  bestandsnaam: string;
  pagina: number | null;
  fragment: string;
  aantalDocumenten: number;
  citaatGevonden: boolean;
}

export interface LijstDekking {
  rijenTotaal: number;
  rijenNietBekeken: number;
  /** null als er niet gekozen is: de hele lijst ging mee, of de vraag was breed. */
  rijenPassend: number | null;
  rijenGetoond: number;
}

/** Een bericht in een gesprek over de lijst van een inventarisatie. */
export interface LijstBericht extends Omit<Bericht, 'modus' | 'bronnen' | 'dekking'> {
  bronnen: RijBron[];
  dekking: LijstDekking | null;
}

/** Een volledige lijst uit alle documenten; op de achtergrond gemaakt. */
export interface Inventarisatie {
  id: string;
  titel: string;
  vraag: string;
  zoekopdracht: string;
  kolommen: { naam: string; uitleg: string }[];
  /** verwerken: loopt nog; gereed: de lijst staat er. */
  status: DocumentStatus;
  foutmelding: string | null;
  createdAt: string;
  ownerNaam: string | null;
  eigen: boolean;
  documentenTotaal: number;
  documentenGelezen: number;
  documentenMislukt: number;
}

export interface Vermelding {
  bestandsnaam: string;
  pagina: number | null;
  waarden: string[];
  citaat: string;
  /** Het citaat staat letterlijk in het document. */
  citaatGevonden: boolean;
}

export interface InventarisatieRij {
  waarden: string[];
  vermeldingen: Vermelding[];
}

export interface InventarisatieDetail extends Inventarisatie {
  documenten: {
    id: string;
    bestandsnaam: string;
    status: DocumentStatus;
    foutmelding: string | null;
    sectiesKlaar: number;
    sectiesTotaal: number;
    aantalVermeldingen: number;
  }[];
  rijen: InventarisatieRij[];
}

export interface Mij {
  sub: string;
  naam: string | null;
  email: string | null;
  beheerder: boolean;
}

export interface Gebruiker {
  id: string;
  gebruikersnaam: string | null;
  voornaam: string | null;
  achternaam: string | null;
  email: string | null;
  actief: boolean;
  beheerder: boolean;
  zelf: boolean;
  aantalKennisbanken: number;
}

export interface TijdelijkWachtwoord {
  id: string;
  tijdelijkWachtwoord: string;
}

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}

async function request<T>(pad: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  const token = await accessToken();
  if (token) headers.set('Authorization', `Bearer ${token}`);
  if (init.body && !(init.body instanceof FormData)) headers.set('Content-Type', 'application/json');

  const resp = await fetch(BASE + pad, { ...init, headers });
  if (!resp.ok) throw await toError(resp);
  if (resp.status === 204) return undefined as T;
  return resp.json() as Promise<T>;
}

async function toError(resp: Response): Promise<ApiError> {
  // De API geeft fouten als application/problem+json.
  try {
    const p = await resp.json();
    return new ApiError(resp.status, p.detail ?? p.title ?? resp.statusText);
  } catch {
    return new ApiError(resp.status, resp.statusText);
  }
}

export const api = {
  kennisbanken: () => request<Kennisbank[]>('/kennisbanken'),
  maakKennisbank: (naam: string, omschrijving: string) =>
    request<Kennisbank>('/kennisbanken', {
      method: 'POST',
      body: JSON.stringify({ naam, omschrijving }),
    }),
  wijzigKennisbank: (id: string, naam: string, omschrijving: string) =>
    request<Kennisbank>(`/kennisbanken/${id}`, {
      method: 'PATCH',
      body: JSON.stringify({ naam, omschrijving }),
    }),
  verwijderKennisbank: (id: string) =>
    request<void>(`/kennisbanken/${id}`, { method: 'DELETE' }),
  /** De volgorde van de kennisbanken in de zijbalk, alleen voor mij; bovenste eerst. */
  zetVolgorde: (ids: string[]) =>
    request<void>('/kennisbanken/volgorde', { method: 'PUT', body: JSON.stringify({ ids }) }),

  leden: (kbId: string) => request<Lid[]>(`/kennisbanken/${kbId}/leden`),
  deel: (kbId: string, email: string) =>
    request<Lid>(`/kennisbanken/${kbId}/leden`, { method: 'POST', body: JSON.stringify({ email }) }),
  verwijderLid: (kbId: string, sub: string) =>
    request<void>(`/kennisbanken/${kbId}/leden/${encodeURIComponent(sub)}`, { method: 'DELETE' }),

  documenten: (kbId: string) => request<KbDocument[]>(`/kennisbanken/${kbId}/documenten`),
  upload: (kbId: string, bestanden: File[]) => {
    const form = new FormData();
    bestanden.forEach((b) => form.append('bestanden', b));
    return request<{ toegevoegd: KbDocument[]; overgeslagen: string[] }>(
      `/kennisbanken/${kbId}/documenten`,
      { method: 'POST', body: form },
    );
  },
  verwijderDocument: (kbId: string, docId: string) =>
    request<void>(`/kennisbanken/${kbId}/documenten/${docId}`, { method: 'DELETE' }),
  inzichtenStatus: (kbId: string) => request<InzichtenStatus>(`/kennisbanken/${kbId}/inzichtenstatus`),
  inzichten: (kbId: string, docId: string) =>
    request<Inzicht[]>(`/kennisbanken/${kbId}/documenten/${docId}/inzichten`),
  maakInzichtenOpnieuw: (kbId: string, docId: string) =>
    request<KbDocument>(`/kennisbanken/${kbId}/documenten/${docId}/inzichten`, { method: 'POST' }),

  /** Gesprekken over de documenten, of over de lijst van één inventarisatie. */
  gesprekken: (kbId: string, inventarisatieId?: string) =>
    request<Gesprek[]>(
      `/kennisbanken/${kbId}/gesprekken${inventarisatieId ? `?inventarisatieId=${inventarisatieId}` : ''}`,
    ),
  maakGesprek: (kbId: string, inventarisatieId?: string) =>
    request<Gesprek>(`/kennisbanken/${kbId}/gesprekken`, {
      method: 'POST',
      body: JSON.stringify({ inventarisatieId }),
    }),
  lijstGesprek: (id: string) => request<Gesprek & { berichten: LijstBericht[] }>(`/gesprekken/${id}`),
  gesprek: (id: string) => request<GesprekDetail>(`/gesprekken/${id}`),
  verwijderGesprek: (id: string) => request<void>(`/gesprekken/${id}`, { method: 'DELETE' }),

  inventarisaties: (kbId: string) =>
    request<Inventarisatie[]>(`/kennisbanken/${kbId}/inventarisaties`),
  maakInventarisatie: (kbId: string, vraag: string) =>
    request<Inventarisatie>(`/kennisbanken/${kbId}/inventarisaties`, {
      method: 'POST',
      body: JSON.stringify({ vraag }),
    }),
  inventarisatie: (kbId: string, id: string) =>
    request<InventarisatieDetail>(`/kennisbanken/${kbId}/inventarisaties/${id}`),
  leesMislukteOpnieuw: (kbId: string, id: string) =>
    request<Inventarisatie>(`/kennisbanken/${kbId}/inventarisaties/${id}/opnieuw`, { method: 'POST' }),
  verwijderInventarisatie: (kbId: string, id: string) =>
    request<void>(`/kennisbanken/${kbId}/inventarisaties/${id}`, { method: 'DELETE' }),

  mij: () => request<Mij>('/mij'),
  gebruikers: () => request<Gebruiker[]>('/gebruikers'),
  maakGebruiker: (voornaam: string, achternaam: string, email: string, beheerder: boolean) =>
    request<TijdelijkWachtwoord>('/gebruikers', {
      method: 'POST',
      body: JSON.stringify({ voornaam, achternaam, email, beheerder }),
    }),
  wijzigGebruiker: (id: string, wijziging: { actief?: boolean; beheerder?: boolean }) =>
    request<void>(`/gebruikers/${id}`, { method: 'PATCH', body: JSON.stringify(wijziging) }),
  resetWachtwoord: (id: string) =>
    request<TijdelijkWachtwoord>(`/gebruikers/${id}/wachtwoord-reset`, { method: 'POST' }),
  verwijderGebruiker: (id: string) => request<void>(`/gebruikers/${id}`, { method: 'DELETE' }),
};

export interface Voortgang {
  gelezen: number;
  totaal: number;
}

export interface StreamHandlers<B = Bron, D = Dekking> {
  bronnen: (bronnen: B[]) => void;
  dekking: (dekking: D) => void;
  token: (tekst: string) => void;
  /** Bij een vraag over alle documenten: hoeveel documenten er al gelezen zijn; over een lijst: rijen. */
  voortgang?: (voortgang: Voortgang) => void;
  /** De vraag wil een volledige lijst; dat kan beter als inventarisatie, met deze tekst. */
  inventarisatie?: (vraag: string) => void;
}

/** Stelt een vraag en leest het antwoord als server-sent events uit de POST-response. */
export async function stelVraag<B = Bron, D = Dekking>(
  gesprekId: string,
  inhoud: string,
  on: StreamHandlers<B, D>,
  signal?: AbortSignal,
): Promise<void> {
  const headers: Record<string, string> = { 'Content-Type': 'application/json' };
  const token = await accessToken();
  if (token) headers.Authorization = `Bearer ${token}`;

  const resp = await fetch(`${BASE}/gesprekken/${gesprekId}/berichten`, {
    method: 'POST',
    headers,
    body: JSON.stringify({ inhoud }),
    signal,
  });
  if (!resp.ok || !resp.body) throw await toError(resp);

  const reader = resp.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = '';
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += value;
    let grens: number;
    while ((grens = buffer.indexOf('\n\n')) >= 0) {
      const blok = buffer.slice(0, grens);
      buffer = buffer.slice(grens + 2);
      let event = 'message';
      let data = '';
      for (const regel of blok.split('\n')) {
        if (regel.startsWith('event: ')) event = regel.slice(7);
        else if (regel.startsWith('data: ')) data += regel.slice(6);
      }
      const payload = JSON.parse(data);
      if (event === 'bronnen') on.bronnen(payload);
      else if (event === 'dekking') on.dekking(payload);
      else if (event === 'token') on.token(payload);
      else if (event === 'voortgang') on.voortgang?.(payload);
      else if (event === 'inventarisatie') on.inventarisatie?.(payload.vraag);
      else if (event === 'fout') throw new ApiError(502, payload.detail);
    }
  }
}
