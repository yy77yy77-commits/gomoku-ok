from flask import Flask, render_template, request, jsonify
import random
import requests

app = Flask(__name__)

CONFIG = {
    "BOARD_SIZE": 15,
    "LLM_API_KEY": "你的API_KEY填在这里",
    "LLM_API_URL": "https://open.bigmodel.cn/api/paas/v4/chat/completions",
    "LLM_MODEL": "glm-4-flash",
    "FREEZE_STEPS": 7,
    "BLOCK_STEPS": 2,
    "ENERGY_MAX": 9,
    "ENERGY_PER_BLOCK": 3,
    "SKILL_COST": 9,
    "BLOCK_COST": 6,
}


def new_game_state():
    return {
        "board": [[0] * CONFIG["BOARD_SIZE"] for _ in range(CONFIG["BOARD_SIZE"])],
        "current_player": 1,
        "game_over": False,
        "winner": None,
        "draw": False,
        "mode": "pve",
        "difficulty": "中等",
        "skill_mode": True,
        "energy": {1: 0, 2: 0},
        "frozen": {},
        "blocked": {},
        "burned": set(),
        "history": [],
        "skill_log": [],
    }


game = new_game_state()


def check_win(board, row, col, player, frozen=None):
    frozen = frozen or {}
    size = CONFIG["BOARD_SIZE"]
    if (row, col) in frozen:
        return False
    for dr, dc in [(0, 1), (1, 0), (1, 1), (1, -1)]:
        count = 1
        r, c = row + dr, col + dc
        while 0 <= r < size and 0 <= c < size and board[r][c] == player and (r, c) not in frozen:
            count += 1; r += dr; c += dc
        r, c = row - dr, col - dc
        while 0 <= r < size and 0 <= c < size and board[r][c] == player and (r, c) not in frozen:
            count += 1; r -= dr; c -= dc
        if count >= 5:
            return True
    return False


def would_win(board, row, col, player, frozen=None):
    board[row][col] = player
    w = check_win(board, row, col, player, frozen)
    board[row][col] = 0
    return w


def evaluate_point(board, r, c, player, frozen=None):
    frozen = frozen or {}
    if board[r][c] != 0:
        return -1
    size = CONFIG["BOARD_SIZE"]
    score = (10 - abs(r - size // 2) - abs(c - size // 2)) * 2
    for dr, dc in [(0, 1), (1, 0), (1, 1), (1, -1)]:
        count = 1
        for i in range(1, 5):
            nr, nc = r + dr * i, c + dc * i
            if 0 <= nr < size and 0 <= nc < size and board[nr][nc] == player and (nr, nc) not in frozen:
                count += 1
            else:
                break
        for i in range(1, 5):
            nr, nc = r - dr * i, c - dc * i
            if 0 <= nr < size and 0 <= nc < size and board[nr][nc] == player and (nr, nc) not in frozen:
                count += 1
            else:
                break
        if count >= 5:   score += 100000
        elif count == 4: score += 10000
        elif count == 3: score += 1000
        elif count == 2: score += 100
        elif count == 1: score += 10
    return score
def get_ai_move(board, difficulty, frozen=None, blocked=None, burned=None):
    frozen = frozen or {}
    blocked = blocked or {}
    burned = burned or set()
    size = CONFIG["BOARD_SIZE"]
    empty_cells = [(r, c) for r in range(size) for c in range(size)
                   if board[r][c] == 0 and (r, c) not in blocked]
    if not empty_cells:
        return None
    for r, c in empty_cells:
        if would_win(board, r, c, 2, frozen):
            return (r, c)
    for r, c in empty_cells:
        if would_win(board, r, c, 1, frozen):
            return (r, c)
    if difficulty == "简单":
        return random.choice(empty_cells)
    if difficulty == "中等":
        best_score, best_move = -1, random.choice(empty_cells)
        for r, c in empty_cells:
            total = max(evaluate_point(board, r, c, 2, frozen) * 1.2,
                        evaluate_point(board, r, c, 1, frozen))
            if total > best_score:
                best_score, best_move = total, (r, c)
        return best_move
    best_score, best_move = -1, random.choice(empty_cells)
    for r, c in empty_cells:
        ai_s = evaluate_point(board, r, c, 2, frozen) * 1.5
        p_s = evaluate_point(board, r, c, 1, frozen)
        board[r][c] = 2
        p_reply = max([evaluate_point(board, pr, pc, 1, frozen)
                       for pr, pc in empty_cells if board[pr][pc] == 0] + [0])
        board[r][c] = 0
        total = max(ai_s, p_s) - (p_reply * 0.5)
        if total > best_score:
            best_score, best_move = total, (r, c)
    return best_move


def add_energy(player):
    if game["energy"][player] < CONFIG["ENERGY_MAX"]:
        game["energy"][player] += 1


def tick_effects():
    for k in list(game["frozen"].keys()):
        game["frozen"][k] -= 1
        if game["frozen"][k] <= 0:
            del game["frozen"][k]
    for k in list(game["blocked"].keys()):
        game["blocked"][k] -= 1
        if game["blocked"][k] <= 0:
            del game["blocked"][k]


def find_winning_cells(player, frozen=None):
    frozen = frozen if frozen is not None else game["frozen"]
    size = CONFIG["BOARD_SIZE"]
    wins = []
    for r in range(size):
        for c in range(size):
            if game["board"][r][c] != 0: continue
            if (r, c) in game["blocked"]: continue
            game["board"][r][c] = player
            if check_win(game["board"], r, c, player, frozen):
                wins.append((r, c))
            game["board"][r][c] = 0
    return wins


def has_playable_move():
    size = CONFIG["BOARD_SIZE"]
    for r in range(size):
        for c in range(size):
            if game["board"][r][c] == 0 and (r, c) not in game["blocked"]:
                return True
    return False


def undo_player_move(player):
    removed = []
    while game["history"]:
        move = game["history"].pop()
        game["board"][move["row"]][move["col"]] = 0
        if game["skill_mode"]:
            game["energy"][move["player"]] = max(0, game["energy"][move["player"]] - 1)
        removed.append(move)
        if move["player"] == player:
            break
    game["current_player"] = player
    return removed


def ai_choose_skill():
    if game["energy"][2] < CONFIG["ENERGY_MAX"]:
        return None
    player_wins = find_winning_cells(1)
    if not player_wins:
        return None
    best_freeze = None
    best_reduction = 0
    player_cells = [(r, c) for r in range(CONFIG["BOARD_SIZE"])
                    for c in range(CONFIG["BOARD_SIZE"])
                    if game["board"][r][c] == 1 and (r, c) not in game["frozen"]]
    for (r, c) in player_cells:
        test_frozen = dict(game["frozen"])
        test_frozen[(r, c)] = CONFIG["FREEZE_STEPS"]
        new_wins = find_winning_cells(1, test_frozen)
        reduction = len(player_wins) - len(new_wins)
        if reduction > best_reduction:
            best_reduction = reduction
            best_freeze = (r, c)
    if best_freeze:
        return ("freeze", best_freeze[0], best_freeze[1])
    r, c = player_wins[0]
    return ("block", r, c)


def ai_apply_skill(action, events):
    skill = action[0]
    if skill == "freeze":
        r, c = action[1], action[2]
        game["frozen"][(r, c)] = CONFIG["FREEZE_STEPS"]
        game["skill_log"].append(f"AI 冻结了 ({r},{c})，{CONFIG['FREEZE_STEPS']} 步内失效")
        events.append({"type": "ai_skill", "skill": "freeze", "row": r, "col": c})
    elif skill == "block":
        r, c = action[1], action[2]
        game["blocked"][(r, c)] = CONFIG["BLOCK_STEPS"]
        game["skill_log"].append(f"AI 封锁了 ({r},{c})")
        events.append({"type": "ai_skill", "skill": "block", "row": r, "col": c})
    cost = CONFIG["BLOCK_COST"] if skill == "block" else CONFIG["SKILL_COST"]
    game["energy"][2] = max(0, game["energy"][2] - cost)


def run_ai_turn(events):
    global game
    guard = 0
    while (game["mode"] == "pve" and game["current_player"] == 2
           and not game["game_over"] and guard < 5):
        guard += 1
        if game["skill_mode"] and game["energy"][2] >= CONFIG["ENERGY_MAX"]:
            action = ai_choose_skill()
            if action:
                ai_apply_skill(action, events)
        move = get_ai_move(game["board"], game["difficulty"],
                           game["frozen"], game["blocked"], game["burned"])
        if not move:
            game["game_over"] = True
            game["draw"] = True
            return
        ai_r, ai_c = move
        game["board"][ai_r][ai_c] = 2
        game["history"].append({"player": 2, "row": ai_r, "col": ai_c})
        add_energy(2)
        tick_effects()
        events.append({"type": "ai", "row": ai_r, "col": ai_c})
        if check_win(game["board"], ai_r, ai_c, 2, game["frozen"]):
            game["game_over"] = True
            game["winner"] = 2
            return
        if not has_playable_move():
            game["game_over"] = True
            game["draw"] = True
            return
        game["current_player"] = 1


def serialize_game():
    return {
        "board": game["board"],
        "current_player": game["current_player"],
        "game_over": game["game_over"],
        "skill_mode": game["skill_mode"],
        "mode": game["mode"],
        "difficulty": game["difficulty"],
        "energy": {str(k): v for k, v in game["energy"].items()},
        "frozen": [{"r": k[0], "c": k[1], "left": v} for k, v in game["frozen"].items()],
        "blocked": [{"r": k[0], "c": k[1], "left": v} for k, v in game["blocked"].items()],
        "burned": [{"r": k[0], "c": k[1]} for k in game["burned"]],
    }
@app.route('/')
def index():
    return render_template('index.html')


@app.route('/api/restart', methods=['POST'])
def restart():
    global game
    data = request.json or {}
    game = new_game_state()
    game["mode"] = data.get("mode", "pve")
    game["difficulty"] = data.get("difficulty", "中等")
    game["skill_mode"] = bool(data.get("skill_mode", True))
    return jsonify({"status": "ok", **serialize_game()})


@app.route('/api/play', methods=['POST'])
def play():
    global game
    if game["game_over"]:
        return jsonify({"status": "error", "msg": "游戏已结束"})
    data = request.json or {}
    try:
        r, c = int(data["row"]), int(data["col"])
    except (KeyError, TypeError, ValueError):
        return jsonify({"status": "error", "msg": "坐标参数错误"})
    size = CONFIG["BOARD_SIZE"]
    if not (0 <= r < size and 0 <= c < size):
        return jsonify({"status": "error", "msg": "坐标越界"})
    if game["board"][r][c] != 0:
        return jsonify({"status": "error", "msg": "该位置已有棋子"})
    if (r, c) in game["blocked"]:
        return jsonify({"status": "error", "msg": "该点被封锁或刚被炸毁，暂不可落子"})
    if game["mode"] == "pve" and game["current_player"] != 1:
        return jsonify({"status": "error", "msg": "还没轮到你"})
    player = game["current_player"]
    game["board"][r][c] = player
    game["history"].append({"player": player, "row": r, "col": c})
    if game["skill_mode"]:
        add_energy(player)
        tick_effects()
    events = [{"type": "player", "player": player, "row": r, "col": c}]
    if check_win(game["board"], r, c, player, game["frozen"]):
        game["game_over"] = True
        game["winner"] = player
        return jsonify({"status": "win", "winner": player, **serialize_game(), "events": events})
    if not has_playable_move():
        game["game_over"] = True
        game["draw"] = True
        return jsonify({"status": "draw", **serialize_game(), "events": events})
    game["current_player"] = 3 - game["current_player"]
    if game["mode"] == "pve" and game["current_player"] == 2:
        run_ai_turn(events)
    if game["game_over"]:
        if game["winner"]:
            return jsonify({"status": "win", "winner": game["winner"], **serialize_game(), "events": events})
        return jsonify({"status": "draw", **serialize_game(), "events": events})
    return jsonify({"status": "ok", **serialize_game(), "events": events})


@app.route('/api/skill', methods=['POST'])
def use_skill():
    global game
    if game["game_over"]:
        return jsonify({"status": "error", "msg": "游戏已结束"})
    if not game["skill_mode"]:
        return jsonify({"status": "error", "msg": "当前是无技能模式"})
    data = request.json or {}
    skill = data.get("skill")
    player = game["current_player"]
    if game["mode"] == "pve" and player != 1:
        return jsonify({"status": "error", "msg": "现在不是你的回合"})
    required = CONFIG["BLOCK_COST"] if skill == "block" else CONFIG["ENERGY_MAX"]
    if game["energy"][player] < required:
        return jsonify({"status": "error", "msg": f"能量不足，需积满 {required} 格"})
    size = CONFIG["BOARD_SIZE"]
    if skill == "freeze":
        try:
            r, c = int(data["row"]), int(data["col"])
        except (KeyError, TypeError, ValueError):
            return jsonify({"status": "error", "msg": "冻结需要指定棋子坐标"})
        if not (0 <= r < size and 0 <= c < size):
            return jsonify({"status": "error", "msg": "坐标越界"})
        if game["board"][r][c] == 0:
            return jsonify({"status": "error", "msg": "这里没有棋子"})
        if (r, c) in game["frozen"]:
            return jsonify({"status": "error", "msg": "该棋子已被冻结"})
        game["frozen"][(r, c)] = CONFIG["FREEZE_STEPS"]
        game["energy"][player] -= CONFIG["SKILL_COST"]
        game["skill_log"].append(f"玩家{player} 冻结了 ({r},{c})，{CONFIG['FREEZE_STEPS']} 步内失效")
        msg = f"❄️ 已冻结 ({r},{c})，{CONFIG['FREEZE_STEPS']} 步内该子失效"
    elif skill == "undo":
        if not game["history"]:
            return jsonify({"status": "error", "msg": "没有可悔的棋"})
        removed = undo_player_move(player)
        game["energy"][player] = max(0, game["energy"][player] - CONFIG["SKILL_COST"])
        game["skill_log"].append(f"玩家{player} 悔棋，撤回 {len(removed)} 步")
        msg = f"↩️ 已撤回最近 {len(removed)} 步棋"
    elif skill == "block":
        try:
            r, c = int(data["row"]), int(data["col"])
        except (KeyError, TypeError, ValueError):
            return jsonify({"status": "error", "msg": "封锁需要指定空点"})
        if not (0 <= r < size and 0 <= c < size):
            return jsonify({"status": "error", "msg": "坐标越界"})
        if game["board"][r][c] != 0:
            return jsonify({"status": "error", "msg": "只能封锁空点"})
        if (r, c) in game["blocked"]:
            return jsonify({"status": "error", "msg": "该点已被封锁"})
        game["blocked"][(r, c)] = CONFIG["BLOCK_STEPS"]
        game["energy"][player] -= CONFIG["BLOCK_COST"]
        game["skill_log"].append(f"玩家{player} 封锁了 ({r},{c})，消耗 {CONFIG['BLOCK_COST']} 格能量")
        msg = f"🔒 已封锁 ({r},{c})，{CONFIG['BLOCK_STEPS']} 步内不可落子（消耗 {CONFIG['BLOCK_COST']} 格）"
    elif skill == "burn":
        try:
            r, c = int(data["row"]), int(data["col"])
        except (KeyError, TypeError, ValueError):
            return jsonify({"status": "error", "msg": "焚烧需要指定空点"})
        if not (0 <= r < size and 0 <= c < size):
            return jsonify({"status": "error", "msg": "坐标越界"})
        if game["board"][r][c] != 0:
            return jsonify({"status": "error", "msg": "只能焚烧空点"})
        if (r, c) in game["burned"]:
            return jsonify({"status": "error", "msg": "该点已被焚烧"})
        game["burned"].add((r, c))
        game["blocked"][(r, c)] = CONFIG["BLOCK_STEPS"]
        game["energy"][player] -= CONFIG["SKILL_COST"]
        game["skill_log"].append(f"玩家{player} 焚烧了 ({r},{c})，{CONFIG['BLOCK_STEPS']} 步内不可落子")
        msg = f"🔥 已焚烧 ({r},{c})，{CONFIG['BLOCK_STEPS']} 步内不可落子"
    else:
        return jsonify({"status": "error", "msg": "未知技能"})
    game["energy"][player] = max(0, game["energy"][player])
    return jsonify({"status": "skill_used", "msg": msg, **serialize_game()})


@app.route('/api/llm', methods=['POST'])
def llm_analysis():
    global game
    api_key = CONFIG["LLM_API_KEY"]
    if api_key == "你的API_KEY填在这里" or not api_key:
        return jsonify({"reply": "【演示模式】当前局势焦灼。建议你抢占中心，例如落子于 (7, 7) 位置。"})
    size = CONFIG["BOARD_SIZE"]
    header = "     " + " ".join([f"{i:2d}" for i in range(size)]) + " (X轴)\\n"
    text = header
    for r in range(size):
        row_str = f"Y{size - 1 - r:2d}  "
        for c in range(size):
            v = game["board"][r][c]
            if (r, c) in game["frozen"]:
                row_str += " f" if v == 1 else " g"
            elif (r, c) in game["burned"]:
                row_str += " #"
            elif (r, c) in game["blocked"]:
                row_str += " !"
            else:
                row_str += " ." if v == 0 else (" X" if v == 1 else " O")
        text += row_str + "\\n"
    log_text = "\\n".join(game["skill_log"][-6:]) if game["skill_log"] else "无"
    prompt = (f"你是五子棋教练。X=黑棋(玩家)，O=白棋(AI)，.=空位，"
              f"f/g=被冻结的黑/白子(失效中)，#=弹坑格(可落子)，!=封锁格(暂时禁用)。"
              f"原点(0,0)在左下角。\\n当前棋盘：\\n{text}\\n最近技能记录：\\n{log_text}\\n"
              f"请用不超过60字分析局势，并给玩家(X)一条落子建议，必须输出格式(x, y)。")
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    data = {"model": CONFIG["LLM_MODEL"],
            "messages": [{"role": "user", "content": prompt}]}
    try:
        resp = requests.post(CONFIG["LLM_API_URL"], headers=headers, json=data, timeout=8)
        if resp.status_code == 200:
            return jsonify({"reply": resp.json()['choices'][0]['message']['content'].strip()})
        return jsonify({"reply": "【网络异常】大模型繁忙。"})
    except Exception:
        return jsonify({"reply": "【网络异常】连接失败，请检查网络。"})


import os

if __name__ == '__main__':
    port = int(os.environ.get("PORT", 5000))
    app.run(host='0.0.0.0', port=port)
