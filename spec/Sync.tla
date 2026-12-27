-------------------------------- MODULE Sync --------------------------------
(***************************************************************************)
(* How Ferry keeps one conversation in step between two agents while the   *)
(* user keeps talking, agents open and close sessions, and Ferry itself    *)
(* can be killed at any point.                                             *)
(*                                                                         *)
(* A turn is a number. A session has a log, which only grows, and a live   *)
(* conversation, which is what the agent shows when it opens the session.  *)
(* They differ after a rewind. An agent reads the live conversation when   *)
(* it loads a session and does not look at the file again until the next   *)
(* time it is opened.                                                      *)
(*                                                                         *)
(* Left out: the size limits, compaction, and what a turn is made of.      *)
(***************************************************************************)
EXTENDS Naturals, Sequences, FiniteSets, TLC

CONSTANTS
    MaxTurns,       \* turns the user says in total
    MaxCrashes,     \* times Ferry is killed
    MaxSessions,    \* room for sessions; the Room invariant shows it is never the limit
    \* Design choices. Each one set to FALSE makes TLC print a history that breaks.
    HoldLock,       \* hold Codex's writer lock from the check until the append is done
    LedgerFirst,    \* record a new session in the ledger before writing its file
    CountOwn,       \* record where Ferry's own turns end, not the file's size afterwards
    MatchTails,     \* compare what is new on both sides before calling it a fork
    KeepLinks       \* keep a session's old link when the conversation moves to a new pair

Agents == {"claude", "codex"}
Other(a) == IF a = "claude" THEN "codex" ELSE "claude"
Sids == 1..MaxSessions

VARIABLES
    count,      \* sessions named so far
    agent, ours, exists,
    log,        \* log[s]: every turn in the file, in file order
    live,       \* live[s]: the conversation the agent shows
    state,      \* "closed", "loaded" (read, not visibly open yet) or "open"
    mem,        \* mem[s]: the conversation the running agent has in memory
    said,       \* number of turns said
    home,       \* home[t]: the session turn t was said in
    ctx,        \* ctx[t]: the conversation the user saw when saying turn t
    links,      \* the ledger, oldest first
    dirty,      \* sessions changed since Ferry last looked at them
    pc, job,    \* Ferry's own progress, lost when it is killed
    crashes,
    needless    \* a new session was made although the old one could have been continued

files == <<count, agent, ours, exists, log, live>>
user  == <<state, mem, said, home, ctx>>
vars  == <<files, user, links, dirty, pc, job, crashes, needless>>

Range(q) == {q[i] : i \in 1..Len(q)}
IsPrefix(p, q) == Len(p) <= Len(q) /\ SubSeq(q, 1, Len(p)) = p
NoJob == [kind |-> "none"]

-----------------------------------------------------------------------------
(* The user and the agents. *)

Init ==
    /\ count = 1
    /\ agent \in {[s \in Sids |-> a] : a \in Agents}
    /\ ours = [s \in Sids |-> FALSE]
    /\ exists = [s \in Sids |-> s = 1]
    /\ log = [s \in Sids |-> <<>>]
    /\ live = [s \in Sids |-> <<>>]
    /\ state = [s \in Sids |-> "closed"]
    /\ mem = [s \in Sids |-> <<>>]
    /\ said = 0
    /\ home = [t \in 1..MaxTurns |-> 0]
    /\ ctx = [t \in 1..MaxTurns |-> <<>>]
    /\ links = <<>>
    /\ dirty = {}
    /\ pc = "idle"
    /\ job = NoJob
    /\ crashes = 0
    /\ needless = FALSE

\* Codex takes its lock before it reads the session, so Ferry sees it from the start. Claude Code
\* announces an open session some time after it has read it.
Locked(s) == HoldLock /\ agent[s] = "codex" /\ pc = "append" /\ job.dst = s

Load(s) ==
    /\ exists[s] /\ state[s] = "closed" /\ said < MaxTurns /\ ~Locked(s)
    /\ state' = [state EXCEPT ![s] = IF agent[s] = "codex" THEN "open" ELSE "loaded"]
    /\ mem' = [mem EXCEPT ![s] = live[s]]
    /\ UNCHANGED <<files, said, home, ctx, links, dirty, pc, job, needless>>

Announce(s) ==
    /\ state[s] = "loaded"
    /\ state' = [state EXCEPT ![s] = "open"]
    /\ UNCHANGED <<files, mem, said, home, ctx, links, dirty, pc, job, needless>>

\* Claude Code's records name their parent, so the live conversation is what the agent had in memory.
\* Codex replays its file from the top, so it is whatever the file holds.
Say(s) ==
    LET t == said + 1 IN
    /\ state[s] = "open" /\ said < MaxTurns
    /\ said' = t
    /\ home' = [home EXCEPT ![t] = s]
    /\ ctx' = [ctx EXCEPT ![t] = mem[s]]
    /\ mem' = [mem EXCEPT ![s] = Append(@, t)]
    /\ log' = [log EXCEPT ![s] = Append(@, t)]
    /\ live' = [live EXCEPT ![s] = Append(IF agent[s] = "claude" THEN mem[s] ELSE @, t)]
    /\ dirty' = dirty \cup {s}
    /\ UNCHANGED <<count, agent, ours, exists, state, links, pc, job, needless>>

\* Codex records a rewind at once, Claude Code only with the next message.
Rewind(s) ==
    /\ state[s] = "open" /\ Len(mem[s]) > 0 /\ said < MaxTurns
    /\ mem' = [mem EXCEPT ![s] = SubSeq(@, 1, Len(@) - 1)]
    /\ IF agent[s] = "codex" /\ Len(live[s]) > 0
       THEN /\ live' = [live EXCEPT ![s] = SubSeq(@, 1, Len(@) - 1)]
            /\ dirty' = dirty \cup {s}
       ELSE UNCHANGED <<live, dirty>>
    /\ UNCHANGED <<count, agent, ours, exists, log, state, said, home, ctx, links, pc, job, needless>>

Close(s) ==
    /\ state[s] = "open"
    /\ state' = [state EXCEPT ![s] = "closed"]
    /\ UNCHANGED <<files, mem, said, home, ctx, links, dirty, pc, job, needless>>

-----------------------------------------------------------------------------
(* Ferry. A link names a session on each side, how much of each log is     *)
(* already on the other side, and the last turn that is (its tip). The     *)
(* newest link that names a session counts.                                *)

SideOf(l, s) == IF l.a.id = s THEN l.a ELSE l.b
PeerOf(l, s) == IF l.a.id = s THEN l.b ELSE l.a
Naming(s) == {i \in 1..Len(links) : links[i].a.id = s \/ links[i].b.id = s}
Known(s) == IF Naming(s) = {} THEN 0 ELSE CHOOSE i \in Naming(s) : \A j \in Naming(s) : j <= i
Side(s, at, tip) == [id |-> s, at |-> at, tip |-> tip]
Tip(q) == IF q = <<>> THEN 0 ELSE q[Len(q)]

\* What a reader returns for session s from offset `at`.
News(s, at) == SelectSeq(live[s], LAMBDA t : \E i \in at + 1..Len(log[s]) : log[s][i] = t)
Rewound(s, tip) == tip # 0 /\ tip \notin Range(live[s])

\* Offset just after turn t in session s.
UpTo(s, t) == CHOOSE i \in 1..Len(log[s]) : log[s][i] = t

RECURSIVE Common(_, _)
Common(p, q) == IF p = <<>> \/ q = <<>> \/ Head(p) # Head(q) THEN 0 ELSE 1 + Common(Tail(p), Tail(q))

\* Reads the source. It may be open and may move on right after.
Look(s) ==
    /\ pc = "idle" /\ s \in dirty /\ exists[s]
    /\ LET k == Known(s)
           mine == IF k = 0 THEN Side(s, 0, 0) ELSE SideOf(links[k], s)
       IN job' = [kind |-> "look", src |-> s, k |-> k, new |-> News(s, mine.at), back |-> Rewound(s, mine.tip),
                  all |-> live[s], end |-> Len(log[s])]
    /\ pc' = "decide"
    /\ dirty' = dirty \ {s}
    /\ UNCHANGED <<files, user, links, needless>>

Rest == pc' = "idle" /\ job' = NoJob

\* Names a new session holding `text`. `old` is the session it replaces, if any, and `back` says
\* whether a rewind on either side is the reason.
Make(text, old, back) ==
    LET n == count + 1
        forced == old # 0 /\ ~back
    IN
    /\ count < MaxSessions
    /\ count' = n
    /\ agent' = [agent EXCEPT ![n] = Other(agent[job.src])]
    /\ ours' = [ours EXCEPT ![n] = TRUE]
    /\ job' = [kind |-> "new", src |-> job.src, end |-> job.end, tip |-> Tip(job.all), dst |-> n,
               text |-> text, k |-> job.k]
    /\ pc' = IF LedgerFirst THEN "save" ELSE "store"
    /\ needless' = (needless \/ (forced /\ (IsPrefix(live[old], job.all) \/ IsPrefix(job.all, live[old]))))
    /\ UNCHANGED <<exists, log, live, links, dirty>>

Decide ==
    /\ pc = "decide"
    /\ UNCHANGED user
    /\ IF job.all = <<>> THEN Rest /\ UNCHANGED <<files, links, dirty, needless>>
       ELSE IF job.k = 0 THEN Make(job.all, 0, FALSE)
       ELSE IF ~exists[PeerOf(links[job.k], job.src).id] THEN Make(job.all, 0, FALSE)
       ELSE LET peer  == PeerOf(links[job.k], job.src)
                d     == peer.id
                moved == News(d, peer.at)
                back  == job.back \/ Rewound(d, peer.tip)
                same  == IF MatchTails THEN Common(job.new, moved) ELSE 0
                fresh == SubSeq(job.new, same + 1, Len(job.new))
                extra == SubSeq(moved, same + 1, Len(moved))
            IN IF fresh = <<>> /\ ~job.back
               THEN \* Nothing to carry. Turns found on both sides are ticked off.
                    /\ links' = IF same = 0 THEN links
                                ELSE [links EXCEPT ![job.k] = [a |-> Side(job.src, job.end, Tip(job.all)),
                                                              b |-> Side(d, UpTo(d, moved[same]), moved[same])]]
                    /\ Rest /\ UNCHANGED <<files, dirty, needless>>
               ELSE IF extra = <<>> /\ ~back
               THEN IF ~ours[d] THEN Make(live[d] \o fresh, 0, FALSE)
                    ELSE IF state[d] = "open"
                    THEN \* Try again once it is closed.
                         /\ dirty' = dirty \cup {job.src}
                         /\ Rest /\ UNCHANGED <<files, links, needless>>
                    ELSE /\ job' = [kind |-> "append", src |-> job.src, end |-> job.end, tip |-> Tip(job.all), dst |-> d,
                                    text |-> fresh, k |-> job.k, seen |-> Len(log[d])]
                         /\ pc' = "append"
                         /\ UNCHANGED <<files, links, dirty, needless>>
               ELSE Make(job.all, d, back)

\* The session may have been opened or added to since the decision; then Ferry starts over.
GiveUp ==
    /\ pc = "append"
    /\ state[job.dst] = "open" \/ Len(log[job.dst]) # job.seen
    /\ dirty' = dirty \cup {job.src}
    /\ Rest
    /\ UNCHANGED <<files, user, links, needless>>

AppendTurns ==
    /\ pc = "append" /\ state[job.dst] # "open" /\ Len(log[job.dst]) = job.seen
    /\ log' = [log EXCEPT ![job.dst] = @ \o job.text]
    /\ live' = [live EXCEPT ![job.dst] = @ \o job.text]
    /\ pc' = "save"
    /\ job' = [job EXCEPT !.kind = "appended"]
    /\ UNCHANGED <<count, agent, ours, exists, user, links, dirty, needless>>

Store ==
    /\ pc = "store"
    /\ exists' = [exists EXCEPT ![job.dst] = TRUE]
    /\ log' = [log EXCEPT ![job.dst] = job.text]
    /\ live' = [live EXCEPT ![job.dst] = job.text]
    /\ IF LedgerFirst THEN Rest ELSE pc' = "save" /\ UNCHANGED job
    /\ UNCHANGED <<count, agent, ours, user, links, dirty, needless>>

Save ==
    /\ pc = "save"
    /\ LET new == job.kind = "new"
           l == [a |-> Side(job.src, job.end, job.tip),
                 b |-> Side(job.dst, IF new THEN Len(job.text)
                                     ELSE IF CountOwn THEN job.seen + Len(job.text)
                                     ELSE Len(log[job.dst]), Tip(job.text))]
       IN /\ links' = IF job.k = 0 \/ (new /\ KeepLinks) THEN Append(links, l) ELSE [links EXCEPT ![job.k] = l]
          /\ IF new /\ LedgerFirst THEN pc' = "store" /\ UNCHANGED job ELSE Rest
    /\ UNCHANGED <<files, user, dirty, needless>>

\* A new run looks at every recent session.
Crash ==
    /\ pc # "idle" /\ crashes < MaxCrashes
    /\ crashes' = crashes + 1
    /\ Rest
    /\ dirty' = {s \in Sids : exists[s]}
    /\ UNCHANGED <<files, user, links, needless>>

Step == (\E s \in Sids : Look(s)) \/ Decide \/ GiveUp \/ AppendTurns \/ Store \/ Save
Ferry == Step /\ UNCHANGED crashes
User == UNCHANGED crashes /\ \E s \in Sids : Load(s) \/ Announce(s) \/ Say(s) \/ Rewind(s) \/ Close(s)
Next == User \/ Ferry \/ Crash

-----------------------------------------------------------------------------
(* What must hold. *)

\* A session the user started holds only what was said in it.
OriginalsUntouched == \A s \in Sids : ~ours[s] => \A t \in Range(log[s]) : home[t] = s

\* Every turn follows exactly the conversation it was said in: nothing missing, repeated or mixed.
Faithful == \A s \in Sids : \A i \in 1..Len(live[s]) : SubSeq(live[s], 1, i - 1) = ctx[live[s][i]]

\* Without a rewind, a new session is made only when the old one could not be continued.
NoNeedlessSession == ~needless

\* Every session Ferry made is in the ledger, so none is mistaken for one the user started.
NoOrphans == pc = "idle" => \A s \in Sids : ours[s] /\ exists[s] => Naming(s) # {}

Room == count < MaxSessions

Quiet == pc = "idle" /\ dirty = {}

\* Once Ferry has caught up, each turn can be found in the other agent too.
CaughtUp == Quiet =>
    \A s \in Sids : \A t \in Range(live[s]) :
        \E r \in Sids : exists[r] /\ agent[r] # agent[s] /\ t \in Range(log[r])

Spec == Init /\ [][Next]_vars
Settle(s) == (Announce(s) \/ Close(s)) /\ UNCHANGED crashes
FairSpec == Init /\ [][User \/ Ferry]_vars /\ WF_vars(Ferry)
            /\ \A s \in Sids : WF_vars(Settle(s))

\* Ferry never chases its own writes: once the user is done, it comes to rest.
ComesToRest == <>[](said = MaxTurns => Quiet)
=============================================================================
