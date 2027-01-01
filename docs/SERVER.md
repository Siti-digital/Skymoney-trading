# Skymoney on your own server

This is the `webserver` branch. It runs on an Ubuntu computer that is always on, and you open it in a browser on your phone or laptop.

- It trades **TEST money only**. POWER cannot be switched on, and Zerodha and the AI companies are blocked.
- It has its own TEST account, trades, settings and scorecard. The desktop app on your laptop is not touched, and nothing is shared between the two.
- The only key it keeps is the read-only Upstox token, in an encrypted file.

## What you need

- Ubuntu 24.04 or newer, 64-bit Intel or AMD
- A free [Tailscale](https://tailscale.com) account
- The file `dist/Skymoney-server.sh` from this branch

## 1. Install

Copy the file to the computer, open a terminal in that folder, and run:

```bash
sudo bash Skymoney-server.sh install
```

It downloads its packages once, which takes a few minutes. At the end it shows a **setup code**. Keep it for step 3.

## 2. Reach it from anywhere

Tailscale is a private network between your own devices. Skymoney stays invisible to the rest of the internet, and no port is opened on your router.

Install Tailscale on the server and sign in:

```bash
curl -fsSL https://tailscale.com/install.sh | sh
```

```bash
sudo tailscale up
```

In the Tailscale admin page, open **DNS** and switch on **MagicDNS** and **HTTPS Certificates**. The name of your computer then appears in a public list of certificates, so first give it a neutral name, such as `box1`, on the **Machines** page. There, also choose **Disable key expiry** for the server, or it signs itself out after 180 days.

```bash
sudo skymoney-server connect
```

It shows the address, like `https://box1.your-network.ts.net`. Install Tailscale on your phone and laptop with the same account, and open that address there.

Never use *Tailscale Funnel* for it. Funnel opens a page to the whole internet. Skymoney refuses visitors who come that way.

## 3. Create your account

The first visit asks for the setup code, a username and a password of at least 12 characters. After that it is a normal sign-in. You stay signed in for 30 days, or until a week without a visit. After five wrong passwords it makes everybody wait, longer each time.

## 4. Live prices

In **Settings**, paste your Upstox Analytics token, then choose **Upstox** under **Prices come from**. If the laptop already uses a token, paste the **same** one. Upstox allows one at a time, and making a new one ends the old one. Upstox also counts the requests of both computers together, so the server uses only half of what is allowed.

## 5. A larger AI model (if you want)

```bash
curl -fsSL https://ollama.com/install.sh | sh
```

```bash
ollama pull qwen3.6:27b
```

That one is about 18 GB and fits a 32 GB graphics card. `granite4.2:30b`, also about 18 GB, is another to try. Then choose the model in **Settings** under **AI**. A larger model explains better. It does not make the engine more accurate, because the AI never changes a signal.

## Every day

Turn on **Automation**. At 9 pm it researches the market and suggests trades. It only trades what you approve, so open the page in the evening, from anywhere, and approve what you like. **Scorecard** shows what the engine promised against what happened. That is the page to judge its accuracy by.

## Commands

| Command | What it does |
|---|---|
| `sudo skymoney-server status` | Is it running, and at which address |
| `sudo bash Skymoney-server.sh install` | Update to a newer file. Your data stays |
| `sudo skymoney-server new-code` | You forgot the password: set up the sign-in again. Trades and the token stay |
| `sudo skymoney-server uninstall` | Remove the program. Your data stays |
| `journalctl -u skymoney-server -n 50` | The last messages of the program |

## How it is protected

- It listens on the computer itself only. Tailscale brings in your own devices over an encrypted connection.
- The password is stored as a slow hash (scrypt). Sign-ins are stored as hashes too.
- The token is encrypted with AES-256-GCM. The key to it is held by systemd and tied to this computer, also to its security chip (TPM) if it has one. A copy of the data folder does not reveal the token.
- Every request must come from a page the server made itself, so another website cannot use your sign-in.
- It runs as its own user, which cannot read your files or change the program.

Somebody with administrator rights on that computer can still read the token. It can only read prices, not trade.

**Backup:** copy `/var/lib/skymoney` while the service is stopped. On another computer, paste the token again.
