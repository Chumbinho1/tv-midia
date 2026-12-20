# Mídia na TV

Painel simples para Linux (GNOME/Ubuntu) que transmite os vídeos do seu computador
(MKV, MP4, AVI…) para a Smart TV pela rede, usando DLNA. Testado com TV LG (webOS);
funciona com qualquer TV ou aparelho compatível com DLNA/UPnP (Samsung, Sony, Philips,
TV Box, VLC no celular…).

Por baixo, ele usa o [Rygel](https://gitlab.gnome.org/GNOME/rygel) como servidor de mídia.
O painel só facilita a configuração.

## O que dá para fazer

- Ligar e desligar a transmissão, e escolher se ela liga junto com o computador
- Escolher o nome que aparece na TV
- Escolher quais pastas compartilhar
- Ver a lista de vídeos que a TV vai encontrar
- Ver quais aparelhos estão assistindo agora
- Liberar o firewall (UFW) para a rede local com um clique (pede a senha do sistema)
- **Tocar na TV**: clique em ▶ ao lado de um vídeo e ele começa a tocar na TV, com
  pausar, avançar/voltar e barra de progresso no computador (qualquer TV DLNA)
- **Controle remoto** (TVs LG webOS): setas, OK, voltar, início, volume, mudo, canais,
  play/pausa, abrir apps (Netflix, YouTube…), trocar entrada HDMI, digitar texto na TV,
  mostrar mensagens na tela, desligar e ligar a TV. As setas, Enter e Backspace do
  teclado também funcionam

## App para Android

A pasta `android/` tem uma versão para celular, que funciona sozinha (sem o PC):

- **Tocar na TV** os vídeos guardados no celular (lista, seletor de arquivos ou
  “Compartilhar › Mídia na TV” em qualquer app), com pausar, avançar e barra de progresso
- **Controle remoto** das TVs LG webOS (direcional, volume, canais, apps, entradas,
  texto, mensagens, ligar e desligar)
- Continua transmitindo com a tela desligada (Wi‑Fi em modo de baixa latência)

O APK é compilado automaticamente pelo GitHub Actions a cada mudança na pasta `android/`
(aba **Actions** › **App Android** › artefato `midia-na-tv-apk`).

## Instalação

Baixe o `.deb` na página de [Releases](../../releases) e instale:

```bash
sudo apt install ./tv-midia_1.3.0_all.deb
```

Depois, abra **Mídia na TV** no menu de aplicativos.

Requer Ubuntu 24.04 ou mais novo (GTK 4 + libadwaita). As dependências, incluindo o
Rygel, são instaladas automaticamente.

## Como assistir na TV (LG)

1. Deixe a TV e o computador na mesma rede (Wi‑Fi ou cabo).
2. No painel, deixe **Transmitir para a TV** ligado e clique em **Liberar acesso da TV**.
3. Na TV, abra o app **Media Player** (ou aperte **Input** no controle).
4. Escolha o servidor com o nome que aparece no painel e navegue até o vídeo.
5. No player da TV, use **Opções** para trocar a faixa de áudio e a legenda.

### Controle remoto (LG)

Na aba **Controle**, clique em **Procurar TV** › **Conectar** e aceite o pedido que
aparece na tela da TV (só na primeira vez). Para ligar a TV pelo app, ative
**Ligar via Wi‑Fi** nas configurações da TV.

### Travando? “Transmissão sem travar”

Vídeos 1080p precisam de 8 a 20 Mbit/s estáveis, o que um Wi‑Fi de 2,4 GHz fraco nem
sempre entrega. O app tem duas ajudas:

- **Otimizar Wi‑Fi**: desliga a economia de energia do Wi‑Fi do computador, que no Linux
  vem ligada e pode atrasar cada pacote em centenas de milissegundos.
- **Versão leve**: o botão ⇣ ao lado de um vídeo (ou da pasta) cria uma cópia em 720p
  com ≈ 2–3 Mbit/s, mantendo os áudios, as legendas e as fontes. O ▶ passa a tocar essa
  cópia. Num i3 de 12ª geração, um episódio de 23 min fica pronto em uns 4 minutos.
  As cópias ficam em `~/.local/share/tv-midia/Versões leves`, que também aparece no
  Media Player da TV.

### Tampa fechada

Com **Continuar com a tampa fechada** ligado (padrão), o notebook não suspende
enquanto a TV estiver assistindo ou um vídeo estiver sendo convertido, mesmo com a
tampa fechada. Uns 3 minutos depois que a transmissão termina, tudo volta ao normal.
Se a bateria cair para 10%, ele libera a suspensão para proteger o notebook. Funciona
mesmo com o app fechado (serviço `tv-midia-guard`).

Se puder, ligar o PC ou a TV por cabo, ou usar a rede de 5 GHz, ajuda ainda mais.

> A TV reproduz o arquivo direto, sem conversão. MKV com H.264/H.265 e áudio AAC/AC3
> funciona na maioria das TVs LG.

## Gerar o pacote

```bash
./build-deb.sh
```

O arquivo `tv-midia_<versão>_all.deb` é gerado na pasta do projeto.

## Arquivos

| Arquivo | O que é |
|---|---|
| `tv_midia.py` | O aplicativo (Python + GTK 4 + libadwaita) |
| `tv_dlna.py` | “Tocar na TV”: descoberta, servidor de streaming e controle DLNA |
| `tv_convert.py` | “Versão leve”: conversão para 720p com ffmpeg, em fila |
| `tv_guard.py` | Vigia que impede a suspensão só durante a transmissão |
| `tv_remote.py` | Controle remoto LG webOS (WebSocket/SSAP, sem dependências) |
| `packaging/` | Atalho do menu, ícone e serviço systemd do usuário |
| `build-deb.sh` | Script que monta o `.deb` |

A configuração fica em `~/.config/rygel.conf`; a TV pareada, em `~/.config/tv-midia/tv.json`.
O “Tocar na TV” usa a porta TCP 8201. O serviço é `rygel-tv.service`
(`systemctl --user status rygel-tv`).

## Licença

MIT
