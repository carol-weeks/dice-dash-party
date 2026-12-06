#!/usr/bin/env python3
"""Plays thousands of computer-only games of Dice Dash Party to check the rules."""
import random
import sys

import dice_dash_party as d


def play(seed, rounds, nplayers):
    rng = random.Random(seed)
    players = [d.Player(d.CHARACTERS[i][0], i, rng.randint(1, 3)) for i in range(nplayers)]
    g = d.Game(players, rounds, bonus=True, rng=rng)
    bought = 0
    while True:
        for _ in range(len(players)):
            p = g.current
            item = d.cpu_item_choice(g, p)
            if item:
                g.use_item(p, item)
            dice = g.roll()
            assert 1 <= len(dice) <= 3 and all(1 <= x <= 10 for x in dice)
            for _ in range(sum(dice)):
                if g.step(p) and p.coins >= d.STAR_PRICE:
                    old = g.buy_star(p)
                    assert g.star != old and d.BOARD[g.star] == "B"
                    bought += 1
            msg, snd, extra = g.land(p)
            assert msg and snd
            if extra == "shop":
                choice = d.cpu_shop_choice(g, p)
                if choice:
                    assert g.buy_item(p, choice)
            for q in players:
                assert q.coins >= 0 and 0 <= q.pos < d.N and len(q.items) <= d.MAX_ITEMS
                assert q.peak >= q.coins
            assert g.next_turn() == (g.turn == 0)
        kind = g.pick_minigame([m.kind for m in d.MINIGAMES])
        mg = d.MG_BY_KEY[kind]
        scores = [d.cpu_score(kind, p.level, rng) for p in players]
        res = g.award(scores, mg.low_better)
        assert res[0][1] == 1 and len(res) == len(players)
        if g.end_round():
            break
    assert g.round == rounds + 1
    g.bonus_stars()
    st = g.standings()
    assert st[0][0] == 1 and len(st) == nplayers
    return bought


def main():
    assert len(d.BOARD) == 32
    assert d.Game.ranks([5, 9, 9, 1]) == [3, 1, 1, 4]
    assert d.Game.ranks([300, 250, 400], low_better=True) == [2, 1, 3]
    total = 0
    games = 3000
    for seed in range(games):
        total += play(seed, d.ROUND_CHOICES[seed % 4], 1 + seed % 4)
    print(f"{games} games played, {total} stars bought, all checks passed")


if __name__ == "__main__":
    sys.exit(main())
