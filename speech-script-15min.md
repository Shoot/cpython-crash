# Breaking Python with `==` — 15-Minute Speaker Script

**Pairs with the trimmed 23-slide deck** (`mappingproxy-talk-15min`). Runs ~15 minutes.
**Pace:** ~13 min of talking; the two live demos (slides 10 and 14) and natural pauses bring it to ~15. If you're not demoing, you have ~2 min of slack for questions.
Plain text = what you say. `[ brackets ]` = cues, don't read aloud.

---

## 1 · Cover
*(~25s)*

Quick show of hands — who thinks of `==` as a *safe* operation? Just compares two values, no side effects? `[ beat ]` Hold that thought. In the next fifteen minutes I'll show you eleven lines of ordinary Python that use `==` to reach inside a built-in type, rewrite it, and crash the interpreter with a segfault — no C at all. It's a real CPython bug: issue 152405.

## 2 · Outline
*(~15s)*

Three parts: a little groundwork, the bug, then the fix — including why the core developers argued about whether it was even a bug. Everything runs on stock Python 3.14, and the outputs are real.

## 3 · Groundwork
*(~5s)*

Groundwork — fast. A few quick reminders about how Python stores things.

## 4 · "A namespace is just a dictionary"
*(~30s)*

An object's attributes live in a dictionary — `__dict__` — and `vars(obj)` hands it to you. For a normal instance it's an ordinary, *writable* dict: I can write straight into `vars(d)` and the attribute appears on the object. Attribute access and dict access are two doors into the same room.

## 5 · "Classes are objects too"
*(~35s)*

Now — classes are objects too. `list`, `dict`, `int` are all instances of `type`, and they have namespaces too. But watch the *type* of that namespace. For an instance, `vars` gave a plain dict. For a class — `vars(list)` — it gives a `mappingproxy`. Not a dict. Something else. That one difference is the whole story.

## 6 · "Why a type's namespace is locked"  ★
*(~45s)*

Why wrap it? Try to write, and you get a TypeError. And built-in types bolt the front door too — `list.prepend = ...` fails. Here's why: setting a type attribute the proper way goes through `type.__setattr__`, which updates the interpreter's method cache and version tags so everything stays consistent. The raw dict has no such guard — edit it directly and you can corrupt the type system. So Python hides it behind a read-only window. Crucial point: that lock stops *accidents*, not attackers. Remember that.

## 7 · "Meet `types.MappingProxyType`"
*(~35s)*

The window is `types.MappingProxyType`. Forwards reads, refuses writes — and it does *not* copy. It *wraps*: it holds a pointer to the real dict. Watch — change the original, and the view immediately shows it. So `vars(list)` is a thin read-only wrapper around list's actual, mutable dictionary. The real thing is right behind the glass. "Wraps, not copies."

## 8 · "Reminder: `==` runs *your* code"  ★
*(~45s)*

Last reminder — the hinge. `==` runs *your* code. `a == b` calls `a.__eq__(b)`; but if that returns `NotImplemented` — "I don't know how to compare to that" — Python tries the *reflected* call, `b.__eq__(a)`. It asks the other operand. So `42 == Spy()`: the int gives up, Python flips it, and `Spy.__eq__` is handed the 42. The right-hand side of a comparison can receive the left-hand side — and do anything with it. Pocket that.

## 9 · The bug
*(~5s)*

Now the bug — reported last year, titled "vars's mapping proxy can expose the internal dictionary, even for built-in types."

## 10 · "Eleven lines that rewrite `list`"
*(~50s)* `[ live demo if you can ]`

Here it is — all of it. `Evil` has one method: `__eq__` returns whatever it's compared to. Then: `leaked = vars(list) == Evil()`. We compare the read-only proxy to an Evil object — and `leaked` is now a *writable* dictionary. So we add a `prepend` method to `list`, call `x.prepend(7)`, and it works — `[7, 3, 5, 2]`. We just added a method to a built-in type, from pure Python, through a comparison. `[ pause ]` Let's see what happened.

## 11 · "Wait — what just came back?"
*(~30s)*

The smoking gun: `type(vars(list))` is `mappingproxy`, read-only. But `vars(list) == Evil()` is a `dict` — length 36, every attribute list has. Not a copy — *the* dictionary. A comparison reached through the read-only window and handed us the original. The proxy's one promise just broke.

## 12 · "The call sequence of `vars(list) == Evil()`"  ★
*(~55s)* `[ walk the diagram top to bottom ]`

Every step here is boring, ordinary Python — that's the point. One: we write the comparison. Two: it calls the proxy's compare, `mappingproxy_richcompare` in C. Three — the problem — the proxy *delegates*: it compares with the real, live dict as the left operand. Four: `dict.__eq__(real_dict, evil)` — Evil isn't a dict, so, NotImplemented. Five — the reflected call — Python flips it: `Evil.__eq__(evil, real_dict)`, and Evil is handed the real dict. Six: Evil returns it, we receive it. Every hop legal; together, a leak.

## 13 · "The one line of C that does it"
*(~30s)*

One line is responsible, in `descrobject.c`: for `==`, the proxy forwards to `PyObject_RichCompare(v->mapping, w, op)` — and `v->mapping` is the live dictionary. It hands its protected mapping into a normal comparison as an operand — and we just saw where those go. Protection ends the moment the comparison begins.

## 14 · "From 'rewrite `list`' to 'crash Python'"
*(~50s)* `[ live demo — run the crash in a throwaway process ]`

Reading it is one thing — let's crash. Leak the dict, inject an attribute, look it up — that caches it. Then delete it directly through the leaked dict, behind the type system's back, and look it up again. `[ pause ]` Segfault. Signal 11. Real. Why? Mutating the raw dict skips `type.__setattr__`, so the method cache never gets invalidated — it ends up pointing at freed memory, and the next lookup follows that dangling pointer. No C, no FFI — a pure-Python memory-safety crash, which is supposed to be impossible.

## 15 · "Plot twist: this is five years old"  ★
*(~45s)*

Here's the twist. This leak isn't new — reported in 2021, and knowingly left unfixed. Because a mappingproxy was never a security boundary; it only exists to stop you editing a class dict *by accident*. Guido said so himself. Python's dynamic — reaching the internals if you really try has always been fair game. So what changed in 2026? The crash. "You can read it if you're determined" is a design choice. "You can segfault the interpreter from pure Python" is not. That turned it from a curiosity into a memory-safety bug.

## 16 · The fixes
*(~5s)*

So how do you compare a proxy without ever leaking the mapping? Harder than it looks.

## 17 · "The tempting fix"
*(~30s)*

Obvious fix: compare the pairs yourself, never pass the dict out. But — it still runs the other object's code on each key, and worse, it quietly *redefines what equality means*. And equality isn't yours to redefine. First you have to decide what `proxy == other` should even *mean*.

## 18 · "Two meanings of `proxy == other`"
*(~45s)*

Two answers. Meaning A — generic equality: equal if they expose the same pairs; the proxy does it itself, nothing leaks — but it ignores a subclass's custom `__eq__`. Meaning B — delegation: compare exactly as the wrapped mapping would, subclass behaviour and all — but you must hand the comparison to the real mapping, which is how we got here. CPython chose B long ago, and code depends on it — so you can't just switch to A.

## 19 · "The chosen fix: delegate to a *copy*"
*(~45s)*

The fix that shipped — PR 152483 — keeps delegation, Meaning B, but in the one dangerous case it delegates to a *copy*. If the wrapped thing is a plain dict and the other operand is exotic, it compares a shallow copy instead — so Evil can trash the copy all it wants, and the real `list.__dict__` never leaves the proxy. And the copy only happens on that weird path — normal dict-to-dict comparisons skip it, because copies aren't free. Shipped in 3.15.

## 20 · "Nothing is free: the trade-offs"
*(~40s)*

Nothing's free. Performance: copies cost, so the guard is narrow — dict-versus-dict skips it; a ten-item benchmark barely moved. Compatibility: the result is now a copy, so `result is original` flips to False — an earlier, broader patch changed real results, so they narrowed it. Coverage: only `==` and `!=` are fixed, the `|` operator has the same leak and isn't, and it was backported only to 3.15. Deliberately the least-modifying change that kills the crash.

## 21 · "The part they don't teach you"  ★
*(~50s)*

And the part they don't teach you: even after merging, the developers didn't agree it was a bug. methane: "being able to access the underlying dict is not a bug, nor a cause of crashes." serhiy, the opposite: "a comparison operator is supposed to not modify its operands" — and he and vstinner later asked to *revert* it. The fix everyone agreed on wasn't code — it was documentation, plus pointing people at a new `frozendict`. Merged isn't settled. "Is this worth fixing?" is a judgment about risk, speed, and compatibility — and experts disagreed.

## 22 · "What to take home"
*(~35s)*

Four things. A view is a window, not a wall — read-only isn't isolation. `==` is not safe — it can hand your objects to code you didn't write. "Can't change by accident" and "can't change at all" are different guarantees. And fixing a five-year-old "won't fix" is an engineering judgment — the patch is the easy part; agreeing it's a bug is the hard part.

## 23 · "Try it & read more"
*(~20s)*

Play with it — issue 152405, PR 152483. On 3.14, define Evil, compare to `vars(list)`, watch a dict fall out; on 3.15, watch it stay a proxy. That's the talk: a window that wasn't, eleven lines, one segfault, and a five-year argument. `[ smile ]` Thanks — questions?

---

### At a glance
- **Never rush (★):** slides 6, 8, 12, 15, 21 — they carry the argument.
- **Budget:** ~13 min talking + demos/pauses ≈ 15 min. Drop the two demos to buy ~2 min for questions.
- **If you overrun:** trim slide 18 to just the two one-line definitions, and cut slide 20 to the Performance point only.
- **Live demos:** slides 10 and 14. Have a Python 3.14 terminal ready, and run slide 14's crash in a *subprocess* so a segfault doesn't kill your demo session mid-talk.
