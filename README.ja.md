# Improve Skills Loop System

[English](README.en.md) · [한국어](README.md) · **日本語** · [简体中文](README.zh-CN.md)

**あるエージェントに伝えた手順を、同じプロジェクトの別のエージェントでも使えます。** たとえば、要約ではタイトルのすぐ下に出典を書くよう Claude Code に伝えると、次に Codex に要約を頼むときも、そのルールを呼び出せます。

![Claude Code に伝えた出典のルールを確認して試用版を共有すると、同じプロジェクトの Codex が次の要約で利用できます。](docs/images/loop.ja.svg)

Codex、Claude Code、Antigravity、Traycer に対応しています。接続したツールの間で **作業手順とその確認方法** を共有します。元の会話は使用したツール側に残り、スキルの版と評価結果はローカルの SQLite に保存されます。

## クイックスタート

[uv](https://docs.astral.sh/uv/getting-started/installation/) と使用する AI ツールを準備します。Python 3.11 以上が必要です。見つからない場合は uv がダウンロードします。**接続するプロジェクトのフォルダー**で実行してください。

```text
uv tool install improve-skills-loop-system
skill-learning setup
```

`setup` は検出したツールの会話ログの場所を登録し、既存の設定とフックを残して学習用フックを追加します。変更内容を先に見るには、2行目を `skill-learning setup --dry-run` に置き換えます。別のプロジェクトでは `setup` だけを繰り返します。

初回の対話型 `setup` で、接続した全プロジェクト共通の毎日のレビュー時刻を尋ねます。現地時刻を `07:30` のように入力すると登録され、モデル利用料が発生する場合があります。Enter でスキップすると次回からは尋ねません。既存の予約は維持します。スクリプトでは `--daily-at 07:30` または `--skip-daily` を指定します。時刻を指定しない非対話実行や `--dry-run` では登録しません。

1. **フックを確認します。** Codex では、使うプロファイルごとに `/hooks` で新しいフックを確認して承認します。Antigravity がワークスペースの信頼を求めたら内容を確認します。Claude Code では個別の承認は不要です。
2. **新しいチャットを開きます。** フックはセッション開始時に読み込まれるため、設定前から開いているチャットには反映されません。
3. **接続を確認します。** 以下のコマンドで残りの設定を確認し、最初の作業後に有効な版と読み取り記録を確認できます。

```text
skill-learning doctor --project .
skill-learning status --project .
```

<details>
<summary>コマンドが見つからない場合と、1行でのインストール</summary>

`skill-learning` が見つからない場合は `uv tool update-shell` を実行し、ターミナルを開き直します。新規インストールと現在のプロジェクトの接続は次の1行でも行えます。

**PowerShell**

```powershell
uv tool install improve-skills-loop-system; if ($LASTEXITCODE -eq 0) { & (Join-Path (uv tool dir --bin) "skill-learning.exe") setup }
```

**Bash / Zsh**

```sh
uv tool install improve-skills-loop-system && "$(uv tool dir --bin)/skill-learning" setup
```

</details>

## ルールが次の作業で使われるまで

1. **振り返り。** 会話が3ターン、またはツールの呼び出しが6回に達すると、現在のモデルがターン終了時に短い振り返りを行うことがあります。英語の「from now on」や韓国語の「앞으로」などもきっかけになります。再利用できる修正指示や、実際の検査で成功した解決方法がある場合にだけ案を作ります。
2. **根拠の確認。** エンジンはターンの終了と、引用した根拠がツールの記録と一致することを確認してから手順と確認方法を保存します。振り返りには現在のセッションのモデルと権限を使います。
3. **試用版の共有。** 同じプロジェクトに後から接続したプロファイルも試用版を受け取ります。同じスキルの別の版を試している場合は、その版を採用するか元に戻した後で新しい版を受け取ります。
4. **再利用。** 依頼が登録済みのフレーズと一致すると、フックが該当する版を読むよう促します。`status` の `active` で有効な版、`usage` で読み取り記録を確認できます。

`skill-learning work --project .` は保留中の案を再確認し、別の版を試しているプロファイルを表示します。

`work` と通常の `daily-review` で長い会話の読み取り漏れを再確認します。シェル通知を含む Codex ターンは、発行済みの読み取り証跡と本文が一致した場合のみ読み取りを記録し、規則は学習しません。`reads_recorded` はその日に新たに記録した件数です。回答への適用は別途確認してください。

<details>
<summary>ファイルで確認できる修正例を試す</summary>

練習用のプロジェクトで次の5行をまとめて送ります。そのターンでエージェントが `summary.md` を更新し、ターンが終わったら `skill-learning work --project .` を実行します。`verification` はプロジェクトからの相対パスです。検査では `expected` と完全に一致する行の有無を調べます。タイトル直下にあるかはファイルを開いて確認してください。

```text
SKILL CORRECTION summary-source
trigger: 文書の要約
procedure: summary.md に要約を書き、タイトルのすぐ下に出典を1行で記す。
verification: summary.md
expected: 出典 · notes.md
```

</details>

## ツール別の接続方法と対応範囲

`setup` は既定で検出したすべてのツールを接続します。対象を絞るには `--target` を必要な回数だけ指定します。たとえば `--target codex --target traycer` は単体の Codex CLI と Traycer を接続します。

| `--target` | 接続先とフックの場所 | 対応機能 |
|---|---|---|
| `codex` | Codex CLI · `$CODEX_HOME/hooks.json` | ターン終了時の学習、試用版の共有、記録の検証と比較実行 |
| `claude` | Claude Code · `.claude/settings.json` | ターン終了時の学習、試用版の共有、記録の検証と比較実行 |
| `antigravity` | Antigravity App / CLI · `.agents/hooks.json` | 入力と親の `Stop` を照合した学習、試用版の共有、ファイル読み取りの確認 |
| `traycer` | Traycer の既定および管理対象の Codex と Claude Code | 各ツールの機能と、検出した ACP のログ取り込み |
| `traycer-acp` | Traycer Antigravity ACP · 会話ログの場所 | 選択したログの取り込みのみ。フックなし |

<details>
<summary>接続例と Codex フックの承認</summary>

```text
skill-learning setup --dry-run
skill-learning setup --project <project-folder> --target codex --target traycer
skill-learning doctor --project .
```

Codex のユーザーフックは既定で `~/.codex/hooks.json` に入ります。承認したプロジェクトと選択したプロファイルだけが学習対象です。定義が変わったら再承認してください。ユーザー設定を使えない場合は `skill-learning setup --target codex --codex-scope project` で `.codex/hooks.json` に追加できます。フォルダーの信頼を求められる場合もあります。端末固有のパスを含む設定はローカルに保持します。

`setup` は各プロファイルの起動コマンドをターミナルと JSON の `next_steps` に出力します。Traycer 管理下の長いパスでは `path must be shorter than SUN_LEN` を避けるため `--no-daemon` が付きます。`doctor` でフォルダーの信頼状態と承認済みフック数を確認できます。

</details>

<details>
<summary>新しいフォルダーを開いたときに接続を確認する</summary>

```text
skill-learning onboarding-install --dry-run
skill-learning onboarding-install
```

Traycer を含む検出済みの Codex と Claude Code のプロファイルに起動時の確認を追加します。Codex の `/hooks` で承認し、新しいセッションを開きます。未接続のフォルダーでは最初の作業前に接続、今回だけスキップ、以後も対象外のいずれかを選べます。

再び質問を表示するには `skill-learning onboarding-exclude --project <folder> --include`、起動時の確認を削除するには `skill-learning onboarding-install --remove` を実行します。

</details>

<details>
<summary>ツールが見つからない場合、Traycer プロファイルと ACP の取り込み</summary>

`No supported client found` はホームの設定フォルダーにも `PATH` にもツールが見つからなかったという意味です。一度起動してからやり直すか、次のうち必要なコマンドを使います。

```text
skill-learning setup --target codex
skill-learning setup --target claude
```

Codex と Claude は初回起動前でも `~/.codex/sessions` と `~/.claude/projects`、または `CODEX_HOME` と `CLAUDE_CONFIG_DIR` 配下の対応する場所を使えます。Antigravity は先に一度起動してフォルダーを作成します。

`--target traycer` に単体の CLI は含まれません。必要に応じて `--target codex` や `--target claude` を追加します。既定の接続では各ツールの標準設定、管理対象では Traycer アカウントの `sessions` または `projects` を参照します。独自のパスは `skill-learning bind --help` で確認できます。ACP では登録したプロジェクトからログを選び、フルパスを指定します。

```text
skill-learning import-antigravity --project . --profile traycer-acp --transcript <transcript_full.jsonl>
```

</details>

## SkillOpt 方式で自動評価と改善を行う

初期設定では無効です。`MODEL_ID` をログイン中のアカウントで使える正確なモデル ID に置き換えます。既定は Codex、`standalone`、`medium` です。Traycer では `--profile traycer-ambient`、Claude Code では `--tool claude` を追加します。

```text
skill-learning optimize --project . --model MODEL_ID --dry-run
skill-learning optimize --project . --model MODEL_ID --enable
skill-learning daily-review --dry-run
```

`--enable` はプロジェクトの設定だけを保存します。下記の手順で OS に `daily-review` を登録してください。毎回プロジェクトごとに1件を処理します。手動の評価ファイルがあるスキルは手動評価を優先し、自動改善から除外します。保存した設定で今すぐ実行するには `skill-learning optimize --project .` を使います。`--disable` を付けると予約時の自動改善を停止します。単発実行には `--enable` を省き `--model MODEL_ID` を指定します。

選択したモデルにスキル本文を渡し、架空の資料を使うテキスト課題を2テーマ各2件生成します。試用版とそのプロファイルの直前の版（初回はスキルなし）を比較し、版を隠して順序を入れ替え、別々のセッションで2回採点します。明確な結果なら採用または復元します。判定が分かれ、試用版に未達の項目がある場合だけ設問別の得点から手順と確認方法を一度修正します。新しい4課題で両方の版を上回った改善版だけを採用し、新しい訂正がなければ共有します。差が不明確なら試用版を維持します。

追加呼び出しは初回で決まれば11回、最大33回です。`--budget` で1回の実行を1～33回に制限できます。`partial` は自動再開し、`error` は原因を解消して手動で再試行します。`extend` の再評価には新しい `--round` を指定します。`skill-learning status --project .` の `optimization_config` と `optimizations` で結果を確認できます。課題・回答・得点はローカル SQLite に保存されます。実際のコマンド実行やファイル変更の成功は確認できません。

## 試用版の採用を手動で判断する

![同じ課題で前の版と試用版を比較し、どちらの結果かを伏せて2回採点します。提案に従うかは利用者が決めます。](docs/images/review.ja.svg)

試用版の共有と比較評価は別の手順です。`skill-learning review` を実行または予約すると、Codex または Claude Code が隔離されたセッションで、同じ課題を前の版と試用版で1回ずつ実行します。初版はスキルを使わない場合と比較します。評価には追加のモデル呼び出しが発生します。

**動作確認は1件から可能です。** 採用または復元の提案には、2つのテーマにそれぞれ異なる固定資料を用意し、各テーマで2件ずつ評価します。評価者は版を知らない状態で同じ設問を2回採点し、元の資料の内容が保たれたかも記録します。結果は `skill-learning assess` で登録します。

| 提案 | 判定の根拠 |
|---|---|
| `keep` 採用 | 全4件で元の内容が保たれ、得点の伸びが採点のばらつきを超えます。 |
| `extend` 試用延長 | 根拠が不十分、差が小さい、または結果が分かれています。 |
| `rollback` 復元 | 評価資料がそろった上で、試用版が元の内容を損なったか、2件以上で採点のばらつきを超えて点数が下がりました。 |

<details>
<summary>比較を実行し、採点して結果を反映する</summary>

プロジェクトで `skill-learning status --project .` を実行します。`active` の `profile` と `skill` をコマンドに使い、`current` を下の `trial` に入れます。ログイン中のアカウントで使える `model` と `effort` を指定します。試用版の作成に使わなかった課題を1〜4件、`review.json` に保存してください。

```json
{
  "trial": "replace-with-current-version",
  "model": "replace-with-model-id",
  "effort": "medium",
  "cases": [
    {
      "id": "case-1",
      "prompt": "launch.md の次のメモを要約してください。金曜日から試験運用を開始します。",
      "rubric": "金曜日の開始を明記し、タイトルのすぐ下に出典として launch.md を記載したか。",
      "materials": {}
    }
  ]
}
```

上の例は動作確認用です。本評価では各課題に一意の `id` とテーマを表す `topic` を付け、`materials` に UTF-8 ファイルの相対パスと SHA-256 ハッシュを登録します。パスの起点は `review.json` のあるフォルダーです。

```text
skill-learning review --project . --profile standalone --skill summary-source --round round-1 --manifest review.json
```

既定は Codex です。Claude Code では `--tool claude` を追加します。同じ回を再実行すると完了した結果を再利用し、未完了の比較だけを行います。ツール、プロファイル、試用版、評価ファイルの変更時は `--round` を変えます。

採点後に次の形式で `scores.json` を保存します。`case` には課題 ID、各 `runtime_id` には `completed` 内の各結果の `evidence.runtime_id` を使います。真偽値の例は実際の独立評価に置き換えます。各配列は同じ設問順での合否です。

```json
{
  "pairs": [
    {
      "case": "case-1",
      "baseline": {
        "runtime_id": "replace-with-baseline-id",
        "scores": [[true, false], [true, false]],
        "preserved": true
      },
      "trial": {
        "runtime_id": "replace-with-trial-id",
        "scores": [[true, true], [true, true]],
        "preserved": true
      }
    }
  ]
}
```

```text
skill-learning assess --project . --review REVIEW_ID --evidence scores.json
```

`REVIEW_ID` は比較結果の `id` です。提案だけでは版は切り替わりません。採用時は `VERSION_ID` に `current` を使います。復元すると該当プロファイルで前に選んでいた状態に戻ります。下のコマンドは**どちらか一方だけ**を実行し、Claude Code なら `--tool claude` を追加します。延長時はどちらも実行しません。

```text
skill-learning keep --project . --profile standalone --skill summary-source --version VERSION_ID
```

```text
skill-learning rollback --project . --profile standalone --skill summary-source
```

</details>

## 評価のスケジュール

予約タスクは手動で用意した課題を優先し、自動改善が有効なプロジェクトでは課題の作成と採点も行います。`daily-review` の `complete` はプロジェクトの確認が終わったことを示します。比較を試みた件数は `attempted_reviews`、待機中のプロジェクト数は `waiting_projects` で確認できます。

`skill-learning daily-review --dry-run` でモデルを呼び出さずに各プロジェクトを確認できます。

- `no-active-trial` の場合は `skill-learning status --project .` の `active` と `reflections` を確認します。新しく破棄された草案には `reason` が付きます。`evidence-not-verified` はユーザーの訂正や成功した検査の記録から引用を確認できなかったことを示します。
- `no-manifest` の場合は `trial_targets` からツールとプロファイルを選び、対応する `trial` を評価用 JSON に入れて `manifest` のパスに保存します。スキルの根拠に使った過去のターンの依頼も評価課題から除外します。
- `invalid-manifest` の場合はファイル名と JSON 形式を確認します。`ready` は比較対象が見つかった状態です。資料のハッシュとツールの認証は実行時に確認します。

<details>
<summary>接続した全プロジェクトを毎日確認する</summary>

初回にスキップした場合は `skill-learning daily-install --at 07:30` で後から登録できます。macOS は launchd、Windows はタスクスケジューラ、Linux は systemd のユーザータイマーを使います。既存の予約は OS 側で管理します。次は Windows のアカウント指定例です。

```powershell
skill-learning daily-review --dry-run
skill-learning daily-install --account "$env:USERDOMAIN\$env:USERNAME" --at 05:00
```

既定のパスは `~/.portable-skill-learning/daily-reviews/<project-id>/review-queue/<skill>.json` です。プレビューで示されたプロジェクトごとのキューに、スキル名を付けた JSON と資料を置きます。毎回接続先を調べ、準備ができた比較をプロジェクトごとに最大1件開始または再開します。結果は状態ディレクトリの `daily-reviews/last-run.json` に残ります。

既定は Codex です。Claude Code の場合は JSON に `"tool": "claude"` を追加します。`profile` がない場合は `traycer-ambient` を優先し、他の適合するプロファイルも探します。既存のキューを使うには、プレビューと `daily-install` の両方にプロジェクトごとに `--queue PROJECT DIRECTORY` を追加します。

</details>

<details>
<summary>Windows で特定の評価を1回だけ予約する</summary>

プロジェクトで PowerShell を開き、プロファイル、スキル、日時を置き換えます。`--due` に UTC オフセットを含めます。例は日本時間の午前5時です。

```powershell
skill-learning schedule `
  --project . --profile 'standalone' --skill 'example-skill' `
  --round 'round-1' --manifest '.\review.json' `
  --account (whoami) --due '2027-01-15T05:00:00+09:00'
```

表示されたタスク名でタスク スケジューラの次回実行を確認します。指定したアカウントでログインしておく必要があります。スリープ中に実行できなかった場合は復帰後に実行されることがあります。

</details>

<details>
<summary>Windows、Linux、macOS で指定した回を毎日実行する</summary>

指定した `review.json` で現地時間の午前5時に実行する例です。同じ回の完了済みの結果は再利用されます。プロジェクトごとにタスク名と絶対パスを分け、接続したアカウントの `PATH` に `codex` を含めます。状態の保存先を変える場合は `review` または `schedule` の前に `--state <absolute-path>` を指定します。

**Windows** · [タスク スケジューラ](https://learn.microsoft.com/en-us/windows/win32/taskschd/starting-an-executable-daily) で毎日のトリガーと「プログラムの開始」を設定します。プログラムには `(Get-Command skill-learning).Source` の出力を使い、引数は次の例を調整します。

```text
review --project "C:\path\to\project" --profile standalone --skill example-skill --round round-1 --manifest "C:\path\to\review.json"
```

**Linux / macOS** · 以下を `run-skill-review.sh` として保存します。`command -v skill-learning` と `command -v codex` で実行ファイルの場所を調べ、パス、プロファイル、スキルを置き換えてください。

```sh
#!/bin/sh
set -eu
export PATH="/absolute/path/to/codex-bin:$PATH"
exec "/absolute/path/to/skill-learning" review \
  --project "/absolute/path/to/project" --profile standalone \
  --skill example-skill --round round-1 --manifest "/absolute/path/to/review.json"
```

**Linux · [systemd](https://www.freedesktop.org/software/systemd/man/latest/systemd.timer.html)**

`~/.config/systemd/user/skill-review.service`

```ini
[Service]
Type=oneshot
ExecStart=/bin/sh "/absolute/path/to/run-skill-review.sh"
```

`~/.config/systemd/user/skill-review.timer`

```ini
[Timer]
OnCalendar=*-*-* 05:00:00
Persistent=true

[Install]
WantedBy=timers.target
```

両方を保存し、タイマーを有効にして次回の実行を確認します。

```sh
systemctl --user daemon-reload
systemctl --user enable --now skill-review.timer
systemctl --user list-timers skill-review.timer
```

**macOS · [launchd](https://developer.apple.com/library/archive/documentation/MacOSX/Conceptual/BPSystemStartup/Chapters/ScheduledJobs.html)**

`~/Library/LaunchAgents/com.example.skill-review.plist`

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
  <dict>
    <key>Label</key>
    <string>com.example.skill-review</string>
    <key>ProgramArguments</key>
    <array>
      <string>/bin/sh</string>
      <string>/absolute/path/to/run-skill-review.sh</string>
    </array>
    <key>StartCalendarInterval</key>
    <dict>
      <key>Hour</key>
      <integer>5</integer>
      <key>Minute</key>
      <integer>0</integer>
    </dict>
  </dict>
</plist>
```

ログイン中のアカウントでファイルを検証し、読み込んで登録結果を確認します。

```sh
plutil -lint "$HOME/Library/LaunchAgents/com.example.skill-review.plist"
launchctl bootstrap "gui/$(id -u)" "$HOME/Library/LaunchAgents/com.example.skill-review.plist"
launchctl print "gui/$(id -u)/com.example.skill-review"
```

</details>

## 更新と削除

**GitHub 正式版の自動更新は任意です。** 0.1.8 以降で有効にすると、接続済みプロジェクトでの入力時または `daily-review` 実行時に、24時間に1回バックグラウンドで確認します。未使用時には実行しません。通常の uv インストールで 0.1.7 以前を利用中の場合、先に1行目を一度実行します。

```text
uv tool upgrade improve-skills-loop-system
skill-learning update --enable
```

`skill-learning update --status` で設定と前回の結果を確認します。`--check` は照会のみ、`--now` は今回のみ更新、`--disable` は自動更新を停止します。アンインストール前にも停止してください。設定は `--state` とは独立したユーザー別の `~/.portable-skill-learning/updates` に保存します。

対象はバージョンを固定していない標準の uv ツールです。Git・ローカル・固定版から正式版に切り替える場合は 0.1.8 公開後に `uv tool install --force --reinstall improve-skills-loop-system` を一度実行し、自動更新を有効にしてください。固定を維持する場合は実行しないでください。

新しい GitHub 正式版があり、GitHub・PyPI・ダウンロードした wheel の SHA-256 が一致する場合のみ更新します。旧版も事前に検証し、照会や検証に失敗すれば現状を維持します。インストールや起動確認に失敗した場合は旧版への復元を試みます。プロジェクトの資料・学習したスキル・フックは変更しません。[リリース手順](https://github.com/GIY0201/Improve-Skills-loop-System/blob/main/docs/releasing.md)

ユーザーフックへ移行する場合は、以前と同じ `--target` で `skill-learning setup` を再実行します。承認するまではプロジェクトのフックを使えます。両方が同じ Codex イベントを受け取っても処理は1回です。学習の根拠と評価の予約は維持されます。

<details>
<summary>GitHub からのインストールと旧 PyPI パッケージからの移行</summary>

リリース前の `main` の最新コミットをインストールするには Git が必要です。

```text
uv tool install "git+https://github.com/GIY0201/Improve-Skills-loop-System.git"
```

旧パッケージ `portable-skill-learning` から移行する場合は、まず接続した各プロジェクトで `skill-learning teardown` を実行して古いフックを解除します。スキルと記録は残ります。

```text
uv tool uninstall portable-skill-learning
uv tool install improve-skills-loop-system
```

各プロジェクトで以前のオプションを使って `skill-learning setup` を再実行します。Codex の場合は新しいフックを承認し、新しいセッションを開始します。

</details>

<details>
<summary>プロジェクトの接続解除とアンインストール</summary>

接続した各プロジェクトで `skill-learning teardown` を実行します。ユーザーフックとの接続と本ツールが追加したプロジェクトフックを解除し、既存の設定と学習の根拠は残します。すべての接続を解除したら共通の Codex 学習フックを削除します。

```text
skill-learning codex-user-uninstall
```

起動時の確認を導入した場合は `skill-learning onboarding-install --remove` を実行します。最後に `uv tool uninstall improve-skills-loop-system` を実行します。

</details>

## 設計の背景と開発

Nous Research の [Hermes Agent](https://github.com/NousResearch/hermes-agent) からは、作業中の修正指示や確認済みの解決方法をスキルに残す仕組みを参考にしました。Microsoft の [SkillOpt](https://github.com/microsoft/SkillOpt) からは、修正に使わなかった課題で効果を確かめる方法を取り入れました。次の作業でルールを試し、比較結果を見て採用を決められます。

[リポジトリ](https://github.com/GIY0201/Improve-Skills-loop-System)のルートでテストを実行します。各コマンドのオプションは `skill-learning <command> --help` で確認できます。

```text
uv run --no-project --with pytest python -m pytest
```

[MIT ライセンス](LICENSE)
