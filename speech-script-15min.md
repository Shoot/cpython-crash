# Breaking Python with `==` — 15-Minute Speaker Script

**Pairs with the trimmed 23-slide deck** (`mappingproxy-talk-15min`). Runs ~15 minutes.
**Pace:** ~13 min of talking; the two live demos (slides 10 and 14) and natural pauses bring it to ~15. If you're not demoing, you have ~2 min of slack for questions.
Plain text = what you say. `[ brackets ]` = cues, don't read aloud.

---

## 1 · Cover
*(~25s)*

Quick show of hands. Who thinks ordinary Python code can make the interpreter access memory it’s already freed? `[ beat ]` Python manages memory for us. We trust the interpreter to keep track of which objects are still alive. I’ll show you eleven lines of Python that break that expectation and make CPython segfault. It starts with `==`.

## 2 · Outline
*(~15s)*

Three parts: a little groundwork, the bug, then the fix — including why the core developers argued about whether it was even a bug. Everything runs on Python 3.14.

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

Why wrap it? Try to write, and you get a TypeError. And built-in types bolt the normal door too — `list.speak = ...` fails. Here's why: setting a type attribute the proper way goes through `type.__setattr__`, which updates the interpreter's method cache and version tags so everything stays consistent. The raw dict has no such guard — edit it directly and you can corrupt the type system. So Python hides it behind a read-only window. Crucial point: that lock stops *accidents*, not attackers. Remember that.

## 7 · "Meet `types.MappingProxyType`"
*(~35s)*

The window is `types.MappingProxyType`. Forwards reads, refuses writes — and it does *not* copy. It *wraps*: it holds a pointer to the real dict. Watch — change the original, and the view immediately shows it. So `vars(list)` is a thin read-only wrapper around list's actual, mutable dictionary. The real thing is right behind the glass. "Wraps, not copies."

## 8 · "Reminder: `==` runs *your* code"  ★
*(~45s)*

Last reminder — the hinge. `==` runs *your* code. `42 == Spy` calls `42.__eq__(Spy)`; but if that returns `NotImplemented` — meaning "I don't know how to compare to that" — Python tries the *reflected* call, `Spy.__eq__(42)`. So, the right-hand side of a comparison can receive the left-hand side — and do anything with it. Pocket that.

## 9 · The bug
*(~5s)*

So how did ordinary Python code crash CPython? It started with a dictionary leak.

## 10 · "Eleven lines that rewrite `list`"
*(~50s)* `[ live demo if you can ]`

Here it is — all of it. `Evil` has one method: `__eq__` returns whatever it's compared to. Then: `leaked = vars(list) == Evil()`. We compare the read-only proxy to an Evil object — and `leaked` is now a *writable* dictionary. So we add a `prepend` method to `list`, call `x.prepend(7)`, and it works — `7` gets added to the beginning. We just added a method to a built-in type, from pure Python, through a comparison. `[ pause ]` Let's see what happened.

## 11 · "Wait — what just came back?"
*(~30s)*

The smoking gun: `type(vars(list))` is `mappingproxy`, read-only. But `vars(list) == Evil()` is a `dict` — containing attributes list has. Not a copy — *the* dictionary. A comparison reached through the read-only window and handed us the original. The proxy's one promise just broke.

## 12 · "The call sequence of `vars(list) == Evil()`"  ★
*(~55s)* `[ walk the diagram top to bottom ]`

Every step here is boring, ordinary Python — that's the point. One: we write the comparison. Two: it calls the proxy's compare, `mappingproxy_richcompare` in C. Three — the problem — the proxy *delegates*: it compares with the real, live dict as the left operand. Four: `real_dict.__eq__(evil)` — Evil isn't a dict, so, NotImplemented. Five — the reflected call — Python flips it: `evil.__eq__(real_dict)`, and Evil is handed the real dict. Six: Evil returns it, we receive it. Every hop legal; together, a leak.

## 13 · "The one line of C that does it"
*(~30s)*

One line is responsible, in `descrobject.c`: for `==`, the proxy forwards to `PyObject_RichCompare(v->mapping, w, op)` — and `v->mapping` is the live dictionary. It hands its protected mapping into a normal comparison as an operand — and we just saw where those go. Protection ends the moment the comparison begins.

## 14 · "But how to crash Python?"
*(~50s)* `[ live demo — run the crash in a throwaway process ]`

Reading it is one thing — let's crash python. Leak the dict, inject an attribute, look it up — that caches it. Then delete it directly through the leaked dict, behind the type system's back, and look it up again. `[ pause ]` Segfault. Signal 11. Real. Why? Mutating the raw dict (line 5) skips `type.__setattr__`, so the method cache never gets invalidated — it ends up pointing at freed memory, and the next lookup follows that dangling pointer.

## 15 · "Plot twist: this is five years old"  ★
*(~45s)*

Here's the twist. This leak isn't new — reported in 2021, and knowingly left unfixed. Because a mappingproxy was never a security boundary; it only exists to stop you editing a class dict *by accident*. Guido said so himself. Python's dynamic — reaching the internals if you really try has always been fair game. So what changed in 2026? The crash. "You can read it if you're determined" is a design choice. "You can segfault the interpreter from pure Python" is not. That turned it from a curiosity into a memory-safety bug.

## 16 · Mappingproxy fixes
*(~5s)*

So how do you compare a proxy without ever leaking the mapping? Harder than it looks.

## 17 · "The tempting fix"
*(~30s)*

Obvious fix: compare the pairs yourself, never pass the dict out. But — it quietly *redefines what equality means*. And equality isn't yours to redefine.

## 18 · "Two meanings of `proxy == other`"
*(~45s)*

Two answers. Meaning A — generic equality: equal if they expose the same pairs; the proxy does it itself, nothing leaks — but it ignores a subclass's custom `__eq__`. Meaning B — delegation: compare exactly as the wrapped mapping would, subclass behavior and all — but you must hand the comparison to the real mapping, which is how we got here. CPython chose B long ago, and code depends on it — so you can't just switch to A.

## 19 · "The chosen fix: delegate to a *copy*"
*(~45s)*

The fix that shipped ~~— PR 152483~~ — keeps delegation, Meaning B, but in the one dangerous case it delegates to a *copy*. If the wrapped thing is a plain dict and the other operand is exotic, it compares a shallow copy instead — so Evil can trash the copy all it wants, and the real `list.__dict__` never leaves the proxy. And the copy only happens on that weird path — normal dict-to-dict comparisons skip it, because copies aren't free. Shipped in 3.15.

## 20 · "Nothing is free: the trade-offs"
*(~40s)*

Nothing's free. Performance: copies cost, so the guard is narrow — dict-versus-dict skips it; a ten-item benchmark barely moved. Compatibility: the result is now a copy, so `result is original` flips to False. Coverage: only `==` and `!=` are fixed.

## 21 · "The part they don't teach you"  ★
*(~50s)*

Even after merging, the developers didn't agree

One proposal was to make changes to a built-in type’s dictionary memory-safe. If that was too hard, freeze the dictionary itself. Then it would stay read-only even if a comparison exposed it.

Another proposal was to have the proxy decline the comparison. Python would then call the other object’s equality method with the read-only proxy. The method can still read the keys and values, so Python can skip the copy. If the method checks for a real dictionary, it might give a different answer.

## 22 · "What to take home"
*(~30s)*

First, even in a language as mature as Python, ordinary code can still uncover a bug in the interpreter.

Second, operators can call methods. With `==`, which method runs depends on the objects on both sides.

Third, knowing what broke still leaves you choices about how to fix it. Copying the dictionary takes time. Passing the proxy to the equality method can change the answer it gives.
