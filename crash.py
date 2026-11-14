class Evil:
    def __eq__(self, other):
        return other
leaked = vars(list) == Evil()
leaked["probe"] = lambda self: ...
hasattr(list, "probe") # True - cached
del leaked["probe"] # delete behind
# the type's back
hasattr(list, "probe")