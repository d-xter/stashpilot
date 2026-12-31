"""After a raid: what your marked steps mean for your quests, so that only the open questions are left to answer.

Handing over what you found and "survive and extract" cannot be marked in a raid. They follow from the other steps here.
"""
import re

from .planner import IN_RAID

FOUND = {"giveItem": ("findItem", "items"), "giveQuestItem": ("findQuestItem", "questItem")}    # hand over -> find, what is the same
SPECIAL = re.compile(r"\bthrough\b|\btransit\b|status effect|\bwhile\b", re.I)      # leaving in a way that the app cannot know
READY, OPEN, IDLE, REST = "ready", "open", "idle", "rest"       # to hand in | not finished | nothing marked | not of this raid


class Debrief:
    """quests: all you have. on: ids of those you did in this raid. done: ids of finished steps, had: those from before the raid
    ids: map ids of the raid, last: those of the map where it ended"""

    def __init__(self, quests, on, done, had, ids, last, died=False):
        self.quests, self.on, self.done, self.had = quests, set(on), set(done), set(had)
        self.ids, self.last, self.died = set(ids), set(last), False
        self.marked = self.done - self.had          # what you did in this raid
        self.handed, self.later = set(), set()      # quests that are over | that you do not hand in yet
        self.auto, self.refused = {}, set()         # {quest id: steps ticked by themselves} | those that you unticked
        self.kept, self.lost = {}, set()            # {quest id: finished steps before you ticked the quest} | gone when you died
        self.set_died(died)

    # ---- what follows from what
    def finds(self, quest, goal):
        """The steps in which you get what this one hands over"""
        kind, what = FOUND.get(goal.raw["type"], ("", ""))
        return [g for g in quest.goals if g.raw["type"] == kind and g.raw.get(what) and g.raw[what] == goal.raw.get(what)]

    def hand_overs(self, quest, goal):
        """The steps that hand over what you get in this one"""
        return [g for g in quest.goals if goal in self.finds(quest, g)]

    def leaves(self, goal):
        """Whether getting out alive is all that this step asks"""
        o = goal.raw
        return o["type"] == "extract" and (o.get("count") or 1) == 1 and not o.get("wearing") and not SPECIAL.search(goal.text) \
            and o.get("exitName") in (None, "", "wiki") and "ExpBonusSurvived" in (o.get("exitStatus") or ["ExpBonusSurvived"])

    def follows(self, quest, done):
        """Steps that are done because of these"""
        out = {g.id for g in quest.goals if (f := self.finds(quest, g)) and all(p.id in done for p in f)}
        if not self.died and all(g.id in done for g in self.must(quest)
                                 if g.raw["type"] in (*IN_RAID, "other") and not self.leaves(g)):
            out |= {g.id for g in quest.goals if self.leaves(g) and self.last & set(g.raw.get("maps") or [])}
        return out - done

    @staticmethod
    def must(quest):
        return [g for g in quest.goals if not g.raw.get("optional")]

    def complete(self, quest):
        must = self.must(quest)
        return bool(must) and all(g.id in self.done for g in must)

    def settle(self, quest):
        base = self.done - self.auto.get(quest.id, set())
        self.auto[quest.id] = self.follows(quest, base) - self.refused
        self.done = base | self.auto[quest.id]
        (self.handed.add if self.complete(quest) and quest.id not in self.later else self.handed.discard)(quest.id)

    # ---- what you change
    def set_died(self, died):
        """Dead players lose the quest items that they found in this raid."""
        self.died = died
        if died:
            for q in self.quests:
                used = {g.raw.get("questItem") for g in q.goals if g.raw["type"] == "plantQuestItem" and g.id in self.done}
                self.lost |= {g.id for g in q.goals if g.raw["type"] == "findQuestItem" and g.id in self.done - self.had
                              and g.raw.get("questItem") not in used}
            self.done -= self.lost | {g.id for q in self.quests for g in q.goals if self.leaves(g) and g.id not in self.had}
        else:
            self.done |= self.lost
            self.lost = set()
        self.kept.clear()
        for q in self.quests:
            for g in q.goals:                       # also those that came along when you ticked the whole quest
                if g.id in self.lost:
                    self.done -= {h.id for h in self.hand_overs(q, g)}
            self.settle(q)

    def tick_step(self, quest, goal, on):
        self.kept.pop(quest.id, None)
        self.later.discard(quest.id)
        (self.done.add if on else self.done.discard)(goal.id)
        (self.refused.discard if on else self.refused.add)(goal.id)
        for g in self.hand_overs(quest, goal):
            self.refused.discard(g.id)
            if not on:
                self.done.discard(g.id)
        self.settle(quest)

    def tick_quest(self, quest, on):
        """On: all of it is done. Off: you do not hand it in yet, or it was a mistake."""
        ids = {g.id for g in quest.goals}
        if on:
            self.kept[quest.id] = self.done & ids
            self.later.discard(quest.id)
            self.refused -= ids
            self.done |= {g.id for g in self.must(quest)}
            self.handed.add(quest.id)
            return
        self.handed.discard(quest.id)
        if quest.id in self.kept:
            self.done = self.done - ids | self.kept.pop(quest.id)
            if self.complete(quest):
                self.later.add(quest.id)
        else:
            self.later.add(quest.id)
            hand = {g.id for g in quest.goals if g.raw["type"] in FOUND} - self.had
            self.refused |= hand
            self.done -= hand

    # ---- what to show
    def here(self, goal):
        maps = goal.raw.get("maps")
        return not maps or bool(self.ids & set(maps))

    def steps(self, quest, everywhere=False):
        """The steps worth a tick -> [Goal], and how many more are left on other maps.
        Not the ones from before this raid, and not handing over what another step finds: that goes along with it."""
        along = lambda g: (f := self.finds(quest, g)) and not any(p.raw.get("optional") for p in f)
        left = [g for g in self.must(quest) if g.id not in self.had and not along(g)]
        show = [g for g in left if everywhere or self.here(g) or g.id in self.marked]
        return show, sum(g not in show and g.id not in self.done for g in left)

    def group(self, quest):
        if self.complete(quest) or quest.id in self.later:
            return READY
        if self.marked & {g.id for g in quest.goals}:
            return OPEN
        steps = [g for g in self.steps(quest)[0] if g.id not in self.done]
        if quest.id not in self.on or not quest.maps or not steps:
            return REST
        # a step without a place on the map could not be marked before
        placed = all(g.raw.get("zones") or g.raw.get("possibleLocations") for g in steps)
        return IDLE if self.marked and placed else OPEN

    def states(self):
        """-> {goal id: finished}"""
        return {g.id: g.id in self.done for q in self.quests for g in q.goals}
