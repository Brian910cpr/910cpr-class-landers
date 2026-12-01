// Isolated SQLite contract witness. Never import into a deployed Edge Function.
import {DatabaseSync} from 'node:sqlite';
import {randomUUID} from 'node:crypto';
export function openFixture(filename) {
  const db = new DatabaseSync(filename);
  db.exec(`
    PRAGMA busy_timeout=5000;
    PRAGMA foreign_keys=ON;
    CREATE TABLE IF NOT EXISTS session (
      ref TEXT PRIMARY KEY, room TEXT NOT NULL, instructor TEXT NOT NULL,
      starts INTEGER NOT NULL, ends INTEGER NOT NULL, max_seats INTEGER NOT NULL
    );
    CREATE TABLE IF NOT EXISTS hold (
      intent TEXT PRIMARY KEY, ref TEXT NOT NULL, room TEXT NOT NULL, instructor TEXT NOT NULL,
      starts INTEGER NOT NULL, ends INTEGER NOT NULL, max_seats INTEGER NOT NULL,
      seats INTEGER NOT NULL, subtotal INTEGER NOT NULL, currency TEXT NOT NULL,
      expires INTEGER NOT NULL, provider TEXT UNIQUE, state TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS provider_attempt (
      intent TEXT PRIMARY KEY REFERENCES hold(intent), retry_key TEXT NOT NULL UNIQUE
    );
    CREATE TABLE IF NOT EXISTS enrollment (
      intent TEXT PRIMARY KEY REFERENCES hold(intent), ref TEXT NOT NULL REFERENCES session(ref), seats INTEGER NOT NULL
    );
    CREATE TABLE IF NOT EXISTS event (provider_event TEXT PRIMARY KEY, intent TEXT NOT NULL REFERENCES hold(intent));
    CREATE TABLE IF NOT EXISTS outbox (
      intent TEXT REFERENCES hold(intent), kind TEXT, PRIMARY KEY(intent,kind)
    );
  `);
  const get = (sql,...args) => db.prepare(sql).get(...args);
  const write = (sql,...args) => db.prepare(sql).run(...args);
  function tx(callback) {
    db.exec('BEGIN IMMEDIATE');
    try {
      const result=callback();
      db.exec('COMMIT');
      return result;
    } catch (e) {
      db.exec('ROLLBACK'); throw e;
    }
  }
  const reject = reason => { throw Error(reason); };
  const held = intent => get('SELECT * FROM hold WHERE intent=?',intent);
  function reserve(admitted, input) {
    // Production must resolve and admit against current evidence under the
    // same Postgres resource locks used to make this hold. Here all inputs
    // are fixture-controlled, with no HTTP or payment API.
    const {intent, seats, now}=input;
    const {offerRef:ref,room,instructor,occupiedFrom:starts,occupiedUntil:ends,seatLimit:max,priceCents,holdUntil:expiry}=admitted;
    const values=[ref,room,instructor,starts,ends,max];
    if (!intent || !Number.isSafeInteger(seats) || seats<1 || !Number.isSafeInteger(priceCents*seats) ||
        priceCents<1 || expiry<=now || starts>=ends) reject('invalid_hold');
    return tx(()=>{
      const old=held(intent);
      if (old) {
        if (old.ref!==ref || old.seats!==seats || old.subtotal!==priceCents*seats ||
            old.room!==room || old.instructor!==instructor || old.starts!==starts ||
            old.ends!==ends || old.max_seats!==max) reject('idempotency_conflict');
        if (old.state==='released'||old.state==='held'&&old.expires<=now) reject('released');
        return old;
      }
      // The epoch lease ends only if no provider session could be made: the
      // state is first changed to opening, then the provider may be invoked.
      write("UPDATE hold SET state='released' WHERE state='held' AND expires<=?",now);
      const geometry=[ref,ends,starts,room,instructor];
      if (get("SELECT 1 FROM session WHERE ref<>? AND starts<? AND ends>? AND (room=? OR instructor=?)",...geometry)||
          get("SELECT 1 FROM hold WHERE state IN ('held','opening','payable') AND ref<>? AND starts<? AND ends>? AND (room=? OR instructor=?)",...geometry))
        reject('conflicting_offer');
      const session=get("SELECT * FROM session WHERE ref=?",ref);
      const pending=get("SELECT * FROM hold WHERE ref=? AND state IN ('held','opening','payable') LIMIT 1",ref);
      for(const existing of [session,pending]) {
        if(existing && (existing.room!==room || existing.instructor!==instructor ||
           existing.starts!==starts || existing.ends!==ends || existing.max_seats!==max)) reject('offer_changed');
      }
      const committed=get("SELECT COALESCE(SUM(seats),0) AS total FROM enrollment WHERE ref=?",ref).total;
      const uncommitted=get("SELECT COALESCE(SUM(seats),0) AS total FROM hold WHERE ref=? AND state IN ('held','opening','payable')",ref).total;
      if (committed + uncommitted + seats > max) reject('capacity');
      write("INSERT INTO hold VALUES(?,?,?,?,?,?,?,?,?,'usd',?,NULL,'held')",intent,...values,seats,priceCents*seats,expiry);
      return held(intent);
    });
  }
  function startProvider(intent, now){
    return tx(()=>{
      const h=held(intent);
      if(!h || !['held','opening'].includes(h.state) || !Number.isSafeInteger(now) || h.expires<=now)
        reject('not_held');
      if(h.state==='held') {
        write("INSERT INTO provider_attempt VALUES(?,?)",intent,randomUUID());
        write("UPDATE hold SET state='opening' WHERE intent=?",intent);
      }
      // Persist before the external call: a timeout and process restart must
      // replay the same provider request with the same key, not open another.
      return get("SELECT retry_key FROM provider_attempt WHERE intent=?",intent).retry_key;
    });
  }
  function bindProvider(intent, provider, retryKey){
    if(!provider || !retryKey)reject('wrong_payment');
    return tx(()=>{
      const attempt=get("SELECT retry_key FROM provider_attempt WHERE intent=?",intent);
      if(attempt?.retry_key!==retryKey)reject('wrong_payment');
      const h=held(intent);
      if(['payable','paid'].includes(h.state) && h.provider===provider)return;
      if(write("UPDATE hold SET state='payable',provider=? WHERE intent=? AND state='opening'",provider,intent).changes!==1)reject('not_opening');
    });
  }
  // The mock verified event is an input from the provider verifier, never
  // from a browser success/return URL or untrusted event metadata.
  function finalize(intent, proof) {
    return tx(()=>{
      const h=held(intent);
      if(!h || proof.verified!==true || proof.status!=='paid' || !proof.event || !proof.provider ||
         h.subtotal!==proof.amount || h.currency!==proof.currency) reject('wrong_payment');
      // A verified webhook can beat the checkout create response. Do not
      // bind from event metadata; the caller must durably retain/retry it.
      if(h.state==='opening' && !h.provider)reject('provider_binding_pending');
      if(h.provider!==proof.provider)reject('wrong_payment');
      const event=get("SELECT intent FROM event WHERE provider_event=?",proof.event);
      if(event && event.intent!==intent)reject('duplicate_event_conflict');
      if(h.state==='released')reject('payment_reconciliation');
      if(h.state==='paid') {
        const enrollment=get("SELECT * FROM enrollment WHERE intent=?",intent);
        if(!enrollment)reject('payment_reconciliation');
        if(!event)write("INSERT INTO event VALUES(?,?)",proof.event,intent);
        return enrollment;
      }
      if(h.state!=='payable')reject('payment_reconciliation');
      const s=get("SELECT * FROM session WHERE ref=?",h.ref);
      if(s && (s.room!==h.room||s.instructor!==h.instructor||s.starts!==h.starts||s.ends!==h.ends||s.max_seats!==h.max_seats))reject('payment_reconciliation');
      // Independent schedule/roster ingestion may add a commitment after the hold.
      // Never confirm a conflicting paid seat; leave its hold for reconciliation.
      const geometry=[h.ref,h.ends,h.starts,h.room,h.instructor];
      if(get("SELECT 1 FROM session WHERE ref<>? AND starts<? AND ends>? AND (room=? OR instructor=?)",...geometry) ||
         get("SELECT 1 FROM hold WHERE state IN ('held','opening','payable') AND ref<>? AND starts<? AND ends>? AND (room=? OR instructor=?)",...geometry))
        reject('payment_reconciliation');
      const committed=get("SELECT COALESCE(SUM(seats),0) AS total FROM enrollment WHERE ref=?",h.ref).total;
      const protectedSeats=get("SELECT COALESCE(SUM(seats),0) AS total FROM hold WHERE ref=? AND state IN ('held','opening','payable')",h.ref).total;
      if(committed+protectedSeats>h.max_seats)reject('payment_reconciliation');
      if(!s)write("INSERT INTO session VALUES(?,?,?,?,?,?)",h.ref,h.room,h.instructor,h.starts,h.ends,h.max_seats);
      write("INSERT INTO event VALUES(?,?)",proof.event,intent);
      write("INSERT INTO enrollment VALUES(?,?,?)",intent,h.ref,h.seats);
      for(const kind of ['customer','instructor'])write("INSERT INTO outbox VALUES(?,?)",intent,kind);
      write("UPDATE hold SET state='paid' WHERE intent=?",intent);
      return get("SELECT * FROM enrollment WHERE intent=?",intent);
    });
  }
  function closeUnpaid(intent, proof) {
    return tx(()=>{
      const h=held(intent);
      if(!h)return;
      if(h.state==='paid'||h.state==='released')return;
      if(h.state==='held'&&h.expires<=proof.now ||
         h.state==='payable'&&proof.verified===true&&proof.provider===h.provider&&proof.status==='expired_unpaid'){
        write("UPDATE hold SET state='released' WHERE intent=?",intent);
      } else reject('payment_may_still_arrive');
    });
  }
  return {db, reserve, startProvider, bindProvider, finalize, closeUnpaid, held};
}
