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

## Instalação

Baixe o `.deb` na página de [Releases](../../releases) e instale:

```bash
sudo apt install ./tv-midia_1.0.0_all.deb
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
| `packaging/` | Atalho do menu, ícone e serviço systemd do usuário |
| `build-deb.sh` | Script que monta o `.deb` |

A configuração fica em `~/.config/rygel.conf`. O serviço é `rygel-tv.service`
(`systemctl --user status rygel-tv`).

## Licença

MIT
