# Breaking Python with `==`

*How a comparison operator can expose a built-in type's private dictionary, mutate the type, and crash the interpreter — a walk through CPython issue [gh-152405](https://github.com/python/cpython/issues/152405).*

We tend to think of `==` as harmless: it looks at two values and returns `True` or `False`, with no side effects. This write-up follows a real CPython bug that breaks that assumption completely. In eleven lines of ordinary Python — no `ctypes`, no C extension — a comparison can reach inside a built-in type such as `list`, hand back its private dictionary, let us add methods to the type, and ultimately segfault the interpreter. Everything below was reproduced on a stock CPython 3.14.

---

## 1. Background

### Namespaces are dictionaries

In Python, an object's attributes live in a dictionary called `__dict__`, and `vars(obj)` returns it. For an ordinary instance this dictionary is plain and writable — you can assign to it directly and the attribute appears on the object:

```python
class Dog: pass
d = Dog()
vars(d)["speak"] = "woof"   # writing straight into the namespace
d.speak                     # 'woof'
```

Classes are objects too — `list`, `dict` and `int` are all instances of `type` — so a class also has a namespace. But the *kind* of object you get back is different:

```python
type(vars(d))        # <class 'dict'>          (an instance)
type(vars(list))     # <class 'mappingproxy'>  (a class)
```

### Why a type's namespace is read-only

A class's `__dict__` is exposed as a `mappingproxy`, and attempts to write to it fail:

```python
vars(list)["prepend"] = f
# TypeError: 'mappingproxy' object does not support item assignment
list.prepend = f
# TypeError: cannot set 'prepend' attribute of immutable type 'list'
```

The reason is not secrecy but integrity. Setting an attribute on a type the proper way goes through `type.__setattr__`, which also updates the interpreter's internal method cache and the type's version tags so that attribute lookups stay consistent. The raw dictionary has no such guard, so writing to it directly could silently corrupt the type system. To prevent this *by accident*, Python wraps the real dictionary in a read-only view. The important subtlety — which becomes the crux of the whole story — is that this lock was designed to stop mistakes, not determined attackers.

### `MappingProxyType` wraps; it does not copy

That read-only view is `types.MappingProxyType`. It forwards reads, refuses writes, and crucially it holds a *pointer* to the underlying mapping rather than a copy:

```python
from types import MappingProxyType
real = {"level": 1}
view = MappingProxyType(real)
real["level"] = 99
view["level"]        # 99  — the view reflects changes to the original
```

So `vars(list)` is a thin, read-only wrapper around `list`'s actual, mutable dictionary. The real object is right there behind the glass.

### `==` runs your code

The last piece is Python's rich-comparison protocol. `a == b` calls `a.__eq__(b)`; if that returns the sentinel `NotImplemented`, Python tries the *reflected* call `b.__eq__(a)`. In other words, the right-hand operand can be handed the left-hand operand as an argument, and may do anything it likes with it:

```python
class Spy:
    def __eq__(self, other):
        print("handed:", other)   # receives the left operand
        return NotImplemented

42 == Spy()   # int.__eq__ gives up -> Spy.__eq__(spy, 42) -> "handed: 42"
```

---

## 2. The bug

Put those pieces together. Define a class whose `__eq__` simply returns whatever it is compared against, and compare it to `vars(list)`:

```python
class Evil:
    def __eq__(self, other):
        return other

leaked = vars(list) == Evil()
type(leaked)   # <class 'dict'>   — not a mappingproxy
len(leaked)    # 36              — the real list.__dict__
```

The read-only window just handed back the original, mutable dictionary. The mechanism is a chain of individually unremarkable steps:

1. `vars(list) == Evil()` calls the proxy's comparison (`mappingproxy_richcompare` in C).
2. For `==`/`!=`, the proxy **delegates** to the wrapped mapping: `PyObject_RichCompare(v->mapping, w, op)`. The live dictionary is now the left operand of an ordinary comparison.
3. `dict.__eq__(real_dict, evil)` returns `NotImplemented`, because `evil` is not a dict.
4. Python falls back to the reflected call `Evil.__eq__(evil, real_dict)` — delivering the real dictionary to attacker-controlled code.
5. `Evil.__eq__` returns it, and the caller now holds `list`'s private `__dict__`.

The offending line in `Objects/descrobject.c` was, before the fix:

```c
static PyObject *
mappingproxy_richcompare(PyObject *self, PyObject *w, int op)
{
    mappingproxyobject *v = (mappingproxyobject *)self;
    if (op == Py_EQ || op == Py_NE)
        return PyObject_RichCompare(v->mapping, w, op);  /* leaks v->mapping */
    Py_RETURN_NOTIMPLEMENTED;
}
```

### From a leak to a rewrite

Once you hold the real dictionary, you can write to it — including on a built-in type:

```python
(vars(list) == Evil())["prepend"] = lambda self, v: self.insert(0, v)
x = [3, 5, 2]
x.prepend(7)
print(x)        # [7, 3, 5, 2]
```

`list` now has a method it never had, added from pure Python through a comparison.

### From a rewrite to a crash

Mutating the raw dictionary bypasses `type.__setattr__`, so the method cache and version tags are never invalidated. Inject an attribute, trigger a lookup (which caches it), delete it directly through the leaked dictionary, then look it up again:

```python
leaked = vars(list) == Evil()
leaked["probe"] = lambda self: ...
hasattr(list, "probe")   # True — now cached
del leaked["probe"]      # deleted behind the type system's back
hasattr(list, "probe")   # dereferences a stale cache entry -> crash
```

On CPython 3.14 this reliably terminates the process with **SIGSEGV** (signal 11): a cached entry points at a freed object, and the next lookup follows the dangling pointer into freed memory. A pure-Python path to a memory-safety crash — something that is supposed to be impossible in Python.

The flaw is not specific to `==`. The dict-merge operator has the same shape: `mappingproxy_or` also unwraps the proxy, so an object with a custom `__ror__` leaks the dictionary through `vars(list) | EvilOr()` as well. It is the delegation *pattern*, not any single operator, that is at fault.

---

## A five-year-old design decision

The leak itself is old. It was reported in 2021 ([gh-88004](https://github.com/python/cpython/issues/88004), bpo-43838) and knowingly left unfixed, because a `mappingproxy` was never intended to be a security boundary — only to prevent *accidental* mutation of a class dictionary. Python is a dynamic language, and deliberately reaching into internals has always been considered fair game. What made the 2026 report different was the crash: "you can read the dictionary if you try hard enough" is a defensible design choice, but "you can segfault the interpreter from pure Python" is a memory-safety problem that is much harder to dismiss.

---

## 3. The fix

### Why the obvious fix is wrong

The tempting fix is to re-implement equality so the dictionary never leaves — compare the key/value pairs directly:

```python
from collections.abc import Mapping
def proxy_eq(proxy, other):
    if not isinstance(other, Mapping):
        return NotImplemented
    return len(proxy) == len(other) and all(
        k in other and proxy[k] == other[k] for k in proxy)
```

This still runs the other object's code (`__eq__` and `__contains__` on each key), and, more importantly, it quietly *redefines what equality means*. Before choosing an implementation, you have to decide what `proxy == other` is even supposed to mean, and there are two defensible answers:

- **Generic mapping equality** — two mappings are equal if they currently expose the same key/value pairs. The proxy performs the comparison itself, so the underlying dictionary never leaves. Safe, but it ignores a `dict` subclass's custom `__eq__`.
- **Transparent delegation** — the proxy compares exactly the way its wrapped mapping would, honouring subclass behaviour. Faithful, but it requires handing the comparison to the real mapping.

CPython chose delegation long ago, and existing code depends on it, so switching to generic equality would change results for ordinary programs.

### The change that shipped

[PR #152483](https://github.com/python/cpython/pull/152483) keeps delegation, but in the one dangerous case delegates to a **copy**. If the wrapped object is an exact `dict` and the other operand is something unusual (not another dict, mappingproxy, `OrderedDict`, or `frozendict`), it compares a shallow copy instead of the original:

```c
if (op == Py_EQ || op == Py_NE) {
    if (PyDict_CheckExact(v->mapping) && !is_dict_like(w)) {
        PyObject *copy = PyDict_Copy(v->mapping);
        PyObject *res  = PyObject_RichCompare(copy, w, op);
        Py_DECREF(copy);
        return res;
    }
    return PyObject_RichCompare(v->mapping, w, op);  /* unchanged fast path */
}
```

`Evil` can now mutate the copy freely; the real `list.__dict__` never leaves the proxy. The patch was merged in July 2026 and shipped in the 3.15 line (backport [#153670](https://github.com/python/cpython/pull/153670)).

### Trade-offs

- **Performance.** Copying is not free for large dictionaries, so the guard is deliberately narrow: dict-vs-dict and proxy-vs-proxy comparisons skip the copy entirely. A ten-item benchmark moved from 74.6 to 73.8 ns — within noise. `OrderedDict` and `frozendict` were left uncopied on purpose, for speed.
- **Compatibility.** The value returned to a custom `__eq__` is now a copy, so an identity check like `result is original` flips from `True` to `False`. An earlier, broader version of the patch actually changed real equality results for custom mappings and had to be narrowed.
- **Coverage.** Only `==`/`!=` is fixed; the `|` operator with the same leak was left alone, and the change was backported only to 3.15, not 3.13 or 3.14. It is intentionally the least-modifying change that removes the crash, not a redesign of the proxy.

### The part worth remembering

The most instructive detail is that the core developers did not agree it was a bug. One maintainer argued that being able to reach the underlying dictionary "is not a bug, nor is it a cause of crashes"; another countered from principle that "a comparison operator is supposed to not modify its operands," and after the merge there was discussion of reverting it. The fix everyone *did* agree on was not code at all: document that `MappingProxyType` does not fully hide its mapping, and point users toward the new `frozendict` type (3.15+) when they need a genuine guarantee. "Merged" turned out not to mean "settled."

---

## Takeaways

- A view is a window, not a wall: read-only access is not the same as isolation.
- `==` is not a side-effect-free operation. Comparison can pass your objects to code you did not write — a fact that matters well beyond this one bug.
- "Cannot be changed by accident" and "cannot be changed at all" are different guarantees; a `mappingproxy` only ever promised the first.
- Fixing a known, five-year-old "won't fix" is an engineering judgement balancing correctness, performance, compatibility and risk — and reasonable experts disagreed on the answer.

---

## Reproduce it yourself

On CPython 3.14 or earlier:

```python
class Evil:
    def __eq__(self, other):
        return other

leaked = vars(list) == Evil()
print(type(leaked))   # <class 'dict'>  — you now hold list.__dict__
```

On 3.15 or newer the same expression returns a copy, and the leak is gone.

## References

- Issue: [python/cpython#152405](https://github.com/python/cpython/issues/152405) — "vars's mapping proxy can expose internal dictionary even for built-in types"
- Fix: [PR #152483](https://github.com/python/cpython/pull/152483) · 3.15 backport: [#153670](https://github.com/python/cpython/pull/153670)
- Prior discussion (2021): [gh-88004](https://github.com/python/cpython/issues/88004), bpo-43838
