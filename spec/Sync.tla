-------------------------------- MODULE Sync --------------------------------
(***************************************************************************)
(* How Ferry keeps one conversation in step between several agents while    *)
(* the user keeps talking, agents open and close sessions, and Ferry       *)
(* itself can be killed at any point.                                      *)
(*                                                                         *)
(* A turn is a number. A session has a log, which only grows, and a live   *)
(* conversation, which is what the agent shows when it opens the session.  *)
(* They differ after a rewind. An agent reads the live conversation when   *)
(* it loads a session and does not look at the file again until the next   *)
(* time it is opened.                                                      *)
(*                                                                         *)
(* The desktop apps are agents like the programs: they load a session when *)
(* it is looked at and keep it open for hours. Codex's app lists only the  *)
(* sessions Codex has read, so Ferry has it read those it made.            *)
(*                                                                         *)
(* Left out: the size limits, compaction, what a turn is made of, and the  *)
(* moment between Grok reading a session and listing it as open. Nothing   *)
(* Ferry can hold closes that one; it lasts well under half a second.      *)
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
    KeepLinks,      \* keep a session's old link when the conversation moves to a new pair
    SearchAll,      \* look for the conversation in sessions linked through a third agent
    HookLocks,      \* the hook looks only while Ferry is not at work, so the ledger is up to date
    ShowAgain,      \* a new run has Codex read what Ferry made earlier, in case it was killed before that
    Hooks,          \* an open session may be given turns along with the user's next message
    Agents          \* the agents in use, out of "claude", "codex" and "grok"

Others(a) == Agents \ {a}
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
    ctx,        \* ctx[t]: the conversation turn t was said in, as the model knew it
    with,       \* with[t]: turns of another session the hook gave the model along with turn t
    links,      \* the ledger, oldest first
    dirty,      \* <<session, agent>> pairs Ferry has yet to look at: the session changed
    pc, job,    \* Ferry's own progress, lost when it is killed
    shown,      \* sessions Ferry made that Codex has read, so that its app lists them
    crashes,
    needless    \* a new session was made although the old one could have been continued

files == <<count, agent, ours, exists, log, live>>
user  == <<state, mem, said, home, ctx, with>>
vars  == <<files, user, links, dirty, pc, job, shown, crashes, needless>>

Range(q) == {q[i] : i \in 1..Len(q)}
IsPrefix(p, q) == Len(p) <= Len(q) /\ SubSeq(q, 1, Len(p)) = p
NoJob == [kind |-> "none"]

-----------------------------------------------------------------------------
(* The ledger. A link names a session on each side, how much of each log is *)
(* already on the other side, and the last turn that is (its tip). Of the  *)
(* links between a session and an agent, the newest counts.                *)

SideOf(l, s) == IF l.a.id = s THEN l.a ELSE l.b
PeerOf(l, s) == IF l.a.id = s THEN l.b ELSE l.a
Naming(s) == {i \in 1..Len(links) : links[i].a.id = s \/ links[i].b.id = s}
Newest(I) == IF I = {} THEN 0 ELSE CHOOSE i \in I : \A j \in I : j <= i
Known(s, x) == Newest({i \in Naming(s) : agent[PeerOf(links[i], s).id] = x})
Side(s, at, tip) == [id |-> s, at |-> at, tip |-> tip]
Tip(q) == IF q = <<>> THEN 0 ELSE q[Len(q)]

\* What a reader returns for session s from offset `at`.
News(s, at) == SelectSeq(live[s], LAMBDA t : \E i \in at + 1..Len(log[s]) : log[s][i] = t)

\* Offset just after turn t in session s. A turn the user took back can be there twice, when it was given
\* again from the other side; the later one is meant.
UpTo(s, t) == CHOOSE i \in 1..Len(log[s]) : log[s][i] = t /\ \A j \in i + 1..Len(log[s]) : log[s][j] # t

\* The user took back something this side had carried. That turn may be there again since, further on.
Rewound(s, side) == side.tip # 0 /\ (side.tip \notin Range(live[s]) \/ UpTo(s, side.tip) > side.at)

RECURSIVE Common(_, _)
Common(p, q) == IF p = <<>> \/ q = <<>> \/ Head(p) # Head(q) THEN 0 ELSE 1 + Common(Tail(p), Tail(q))

\* Sessions tied to s by links, directly or through others.
RECURSIVE Reach(_)
Reach(S) == LET T == S \cup UNION {{links[i].a.id, links[i].b.id} : i \in {j \in 1..Len(links) : links[j].a.id \in S \/ links[j].b.id \in S}}
            IN IF T = S THEN S ELSE Reach(T)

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
    /\ with = [t \in 1..MaxTurns |-> <<>>]
    /\ links = <<>>
    /\ dirty = {}
    /\ pc = "idle"
    /\ job = NoJob
    /\ shown = {}
    /\ crashes = 0
    /\ needless = FALSE

Changed(s) == {<<s, x>> : x \in Others(agent[s])}

\* Codex takes its lock before it reads the session, so Ferry sees it from the start. Claude Code
\* announces an open session some time after it has read it. For Grok this is the moment left out.
Locked(s) == pc = "write" /\ job.dst = s /\ (agent[s] = "grok" \/ (agent[s] = "codex" /\ HoldLock))

Load(s) ==
    /\ exists[s] /\ state[s] = "closed" /\ said < MaxTurns /\ ~Locked(s)
    /\ state' = [state EXCEPT ![s] = IF agent[s] = "claude" THEN "loaded" ELSE "open"]
    /\ mem' = [mem EXCEPT ![s] = live[s]]
    /\ UNCHANGED <<files, said, home, ctx, with, links, dirty, pc, job, needless>>

Announce(s) ==
    /\ state[s] = "loaded"
    /\ state' = [state EXCEPT ![s] = "open"]
    /\ UNCHANGED <<files, mem, said, home, ctx, with, links, dirty, pc, job, needless>>

\* The hook reads both logs and gives what is new on the other side, when nothing is new on this one. It
\* writes nothing: the turns get into the log with the message. When the user has just gone back in
\* Claude Code, the turns would not follow on what the model has; readers then take them for a text.
CanTake(s) == Hooks /\ agent[s] # "grok"
Offers(s) == {<<>>} \cup
    {LET l == links[Known(s, x)]
         theirs == News(PeerOf(l, s).id, PeerOf(l, s).at)
     IN SubSeq(theirs, Len(News(s, SideOf(l, s).at)) + 1, Len(theirs)) :
        x \in {y \in Others(agent[s]) :
            /\ CanTake(s) /\ (HookLocks => pc = "idle") /\ mem[s] = live[s] /\ Known(s, y) # 0
            /\ LET l == links[Known(s, y)]
                   p == PeerOf(l, s)
                   mine == News(s, SideOf(l, s).at)
               IN /\ exists[p.id] /\ ~Rewound(p.id, p) /\ ~Rewound(s, SideOf(l, s))
                  /\ Common(News(p.id, p.at), mine) = Len(mine)}}

\* Claude Code's records name their parent, so the live conversation is what the agent had in memory.
\* Codex and Grok replay their files from the top, so it is whatever the file holds.
Say(s) == \E g \in Offers(s) :
    LET t == said + 1 IN
    /\ state[s] = "open" /\ said < MaxTurns /\ ~(pc = "write" /\ job.dst = s)
    /\ said' = t
    /\ home' = [home EXCEPT ![t] = s]
    /\ ctx' = [ctx EXCEPT ![t] = mem[s] \o g]
    /\ with' = [with EXCEPT ![t] = g]
    /\ mem' = [mem EXCEPT ![s] = @ \o Append(g, t)]
    /\ log' = [log EXCEPT ![s] = @ \o Append(g, t)]
    /\ live' = [live EXCEPT ![s] = (IF agent[s] = "claude" THEN mem[s] ELSE @) \o Append(g, t)]
    /\ dirty' = dirty \cup Changed(s)
    /\ UNCHANGED <<count, agent, ours, exists, state, links, pc, job, needless>>

\* `q` without its last turn and what the hook gave along with it.
Back(s, q) == SubSeq(q, 1, Len(q) - 1 - (IF home[q[Len(q)]] = s THEN Len(with[q[Len(q)]]) ELSE 0))

\* Codex and Grok record a rewind at once, Claude Code only with the next message.
Rewind(s) ==
    /\ state[s] = "open" /\ Len(mem[s]) > 0 /\ said < MaxTurns
    /\ mem' = [mem EXCEPT ![s] = Back(s, @)]
    /\ IF agent[s] # "claude" /\ Len(live[s]) > 0
       THEN /\ live' = [live EXCEPT ![s] = Back(s, @)]
            /\ dirty' = dirty \cup Changed(s)
       ELSE UNCHANGED <<live, dirty>>
    /\ UNCHANGED <<count, agent, ours, exists, log, state, said, home, ctx, with, links, pc, job, needless>>

Close(s) ==
    /\ state[s] = "open"
    /\ state' = [state EXCEPT ![s] = "closed"]
    /\ UNCHANGED <<files, mem, said, home, ctx, with, links, dirty, pc, job, needless>>

-----------------------------------------------------------------------------
(* Ferry. *)

\* Reads the source, to carry it to agent x. It may be open and may move on right after.
Look(s, x) ==
    /\ pc = "idle" /\ <<s, x>> \in dirty /\ exists[s]
    /\ LET k == Known(s, x)
           last == IF k # 0 THEN k ELSE Newest(Naming(s))
           mine == IF k = 0 THEN Side(s, 0, 0) ELSE SideOf(links[k], s)
       IN job' = [kind |-> "look", src |-> s, to |-> x, k |-> k, new |-> News(s, mine.at),
                  back |-> last # 0 /\ Rewound(s, SideOf(links[last], s)),
                  all |-> live[s], end |-> Len(log[s])]
    /\ pc' = "decide"
    /\ dirty' = dirty \ {<<s, x>>}
    /\ UNCHANGED <<files, user, links, needless>>

Rest == pc' = "idle" /\ job' = NoJob

\* Sessions of the target agent that hold this conversation up to some point. One that is ahead does not count after a rewind, and neither does one that was itself rewound: the
\* user took those turns back.
Holding == {d \in Reach({job.src}) :
    /\ agent[d] = job.to /\ exists[d] /\ live[d] # <<>>
    /\ \A i \in Naming(d) : ~Rewound(d, SideOf(links[i], d))
    /\ IsPrefix(live[d], job.all) \/ (IsPrefix(job.all, live[d]) /\ ~job.back)}

\* Names a new session holding `text`.
Make(text) ==
    LET n == count + 1
        could == {d \in Reach({job.src}) : ours[d] /\ exists[d] /\ agent[d] = job.to /\ live[d] # <<>>
                                           /\ (IsPrefix(live[d], job.all) \/ IsPrefix(job.all, live[d]))}
    IN
    /\ count < MaxSessions
    /\ count' = n
    /\ agent' = [agent EXCEPT ![n] = job.to]
    /\ ours' = [ours EXCEPT ![n] = TRUE]
    /\ job' = [kind |-> "new", src |-> job.src, end |-> job.end, tip |-> Tip(job.all), dst |-> n,
               text |-> text, k |-> job.k]
    /\ pc' = IF LedgerFirst THEN "save" ELSE "store"
    /\ needless' = (needless \/ \E d \in could : \A s \in Reach({job.src}) : live[s] = log[s])
    /\ UNCHANGED <<exists, log, live, links, dirty>>

Again == dirty' = dirty \cup {<<job.src, job.to>>}

\* Adds `fresh` to session d, or to a copy when Ferry did not make d.
Extend(d, fresh, k) ==
    IF ~ours[d] /\ ~(CanTake(d) /\ state[d] = "open") THEN Make(live[d] \o fresh)
    ELSE IF state[d] = "open"
    THEN \* Try again once it is closed.
         Again /\ Rest /\ UNCHANGED <<files, links, needless>>
    ELSE /\ job' = [kind |-> "append", src |-> job.src, to |-> job.to, end |-> job.end, tip |-> Tip(job.all), dst |-> d,
                    text |-> fresh, k |-> k, seen |-> Len(log[d]), was |-> live[d]]
         /\ pc' = "append"
         /\ UNCHANGED <<files, links, dirty, needless>>

\* The session linked directly will not do. Another one of the same agent may hold the conversation,
\* because it got there through a third agent; otherwise `last` is what remains.
Search(last) ==
    LET found == IF SearchAll THEN Holding ELSE {}
        best  == {d \in found : ours[d]}
        d     == Newest(IF best # {} THEN best ELSE found)
    IN IF found = {} THEN last
       ELSE IF Len(live[d]) >= Len(job.all)
       THEN \* Already there.
            /\ links' = Append(links, [a |-> Side(job.src, job.end, Tip(job.all)), b |-> Side(d, UpTo(d, Tip(job.all)), Tip(job.all))])
            /\ Rest /\ UNCHANGED <<files, dirty, needless>>
       ELSE Extend(d, SubSeq(job.all, Len(live[d]) + 1, Len(job.all)), 0)

Decide ==
    /\ pc = "decide"
    /\ UNCHANGED user
    /\ IF job.all = <<>> THEN Rest /\ UNCHANGED <<files, links, dirty, needless>>
       ELSE IF job.k = 0 THEN Search(Make(job.all))
       ELSE IF ~exists[PeerOf(links[job.k], job.src).id] THEN Search(Make(job.all))
       ELSE LET peer  == PeerOf(links[job.k], job.src)
                d     == peer.id
                moved == News(d, peer.at)
                back  == job.back \/ Rewound(d, peer)
                same  == Common(job.new, moved)
                fresh == SubSeq(job.new, same + 1, Len(job.new))
                extra == SubSeq(moved, same + 1, Len(moved))
            IN IF fresh = <<>> /\ ~job.back
               THEN \* Nothing to carry. Turns found on both sides are ticked off.
                    /\ links' = IF same = 0 THEN links
                                ELSE [links EXCEPT ![job.k] = [a |-> Side(job.src, job.end, Tip(job.all)),
                                                              b |-> Side(d, UpTo(d, moved[same]), moved[same])]]
                    /\ Rest /\ UNCHANGED <<files, dirty, needless>>
               ELSE IF extra = <<>> /\ ~back
               THEN IF ours[d] THEN Extend(d, fresh, job.k) ELSE Search(Extend(d, fresh, job.k))
               ELSE Search(Make(job.all))

\* Turns and recorded rewinds both make the file longer.
Same(d) == Len(log[d]) = job.seen /\ (agent[d] = "claude" \/ live[d] = job.was)

\* The session may have been opened or added to since the decision; then Ferry starts over.
GiveUp ==
    /\ pc = "append"
    /\ state[job.dst] = "open" \/ ~Same(job.dst)
    /\ Again
    /\ Rest
    /\ UNCHANGED <<files, user, links, needless>>

\* The write follows the check at once. An agent can start up in between, but nobody gets a message
\* in.
Check ==
    /\ pc = "append" /\ state[job.dst] # "open" /\ Same(job.dst)
    /\ pc' = "write"
    /\ UNCHANGED <<files, user, links, dirty, job, needless>>

Write ==
    /\ pc = "write"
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
    /\ IF ~LedgerFirst THEN pc' = "save" /\ UNCHANGED job
       ELSE IF agent[job.dst] = "codex" THEN pc' = "show" /\ UNCHANGED job
       ELSE Rest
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

\* Reading changes nothing in the session. The user can have opened it before.
Show ==
    /\ pc = "show"
    /\ shown' = shown \cup {job.dst}
    /\ Rest
    /\ UNCHANGED <<files, user, links, dirty, needless>>

Made == {s \in Sids : ours[s] /\ exists[s] /\ agent[s] = "codex" /\ Naming(s) # {}}

\* A new run looks at every recent session.
Crash ==
    /\ pc # "idle" /\ crashes < MaxCrashes
    /\ crashes' = crashes + 1
    /\ Rest
    /\ dirty' = UNION {Changed(s) : s \in {r \in Sids : exists[r]}}
    /\ shown' = IF ShowAgain THEN shown \cup Made ELSE shown
    /\ UNCHANGED <<files, user, links, needless>>

Step == \/ Show
        \/ /\ (\E s \in Sids, x \in Agents : Look(s, x)) \/ Decide \/ GiveUp \/ Check \/ Write \/ Store \/ Save
           /\ UNCHANGED shown
Ferry == Step /\ UNCHANGED crashes
User == UNCHANGED <<shown, crashes>> /\ \E s \in Sids : Load(s) \/ Announce(s) \/ Say(s) \/ Rewind(s) \/ Close(s)
Next == User \/ Ferry \/ Crash

-----------------------------------------------------------------------------
(* What must hold. *)

\* A session the user started holds only what was said in it, and what the hook gave along with that.
OriginalsUntouched == \A s \in Sids : ~ours[s] => \A t \in Range(log[s]) :
    home[t] = s \/ \E u \in 1..said : home[u] = s /\ t \in Range(with[u])

\* Every turn follows exactly the conversation it was said in: nothing missing, repeated or mixed.
Faithful == \A s \in Sids : \A i \in 1..Len(live[s]) : SubSeq(live[s], 1, i - 1) = ctx[live[s][i]]

\* Without a rewind, a new session is made only when the old one could not be continued.
NoNeedlessSession == ~needless

\* Every session Ferry made is in the ledger, so none is mistaken for one the user started.
NoOrphans == pc = "idle" => \A s \in Sids : ours[s] /\ exists[s] => Naming(s) # {}

Room == count < MaxSessions

Quiet == pc = "idle" /\ dirty = {}

\* Once Ferry has caught up, each turn can be found in every other agent too, unless the user took
\* it back where it was said.
CaughtUp == Quiet =>
    \A t \in 1..said : t \in Range(live[home[t]]) => \A x \in Others(agent[home[t]]) :
        \E r \in Sids : exists[r] /\ agent[r] = x /\ t \in Range(log[r])

\* Once Ferry has caught up, Codex's app lists every session Ferry made there.
Listed == Quiet => Made \subseteq shown

Spec == Init /\ [][Next]_vars
Settle(s) == (Announce(s) \/ Close(s)) /\ UNCHANGED <<shown, crashes>>
FairSpec == Init /\ [][User \/ Ferry]_vars /\ WF_vars(Ferry)
            /\ \A s \in Sids : WF_vars(Settle(s))

\* Ferry never chases its own writes: once the user is done, it comes to rest.
ComesToRest == <>[](said = MaxTurns => Quiet)
=============================================================================
