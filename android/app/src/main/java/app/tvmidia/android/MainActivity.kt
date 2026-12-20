package app.tvmidia.android

import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.activity.viewModels
import androidx.compose.foundation.clickable
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.automirrored.filled.Send
import androidx.compose.material.icons.filled.Apps
import androidx.compose.material.icons.filled.FastForward
import androidx.compose.material.icons.filled.FastRewind
import androidx.compose.material.icons.filled.FolderOpen
import androidx.compose.material.icons.filled.Forward30
import androidx.compose.material.icons.filled.Home
import androidx.compose.material.icons.filled.Info
import androidx.compose.material.icons.filled.Input
import androidx.compose.material.icons.filled.KeyboardArrowDown
import androidx.compose.material.icons.filled.KeyboardArrowLeft
import androidx.compose.material.icons.filled.KeyboardArrowRight
import androidx.compose.material.icons.filled.KeyboardArrowUp
import androidx.compose.material.icons.filled.Pause
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material.icons.filled.PowerSettingsNew
import androidx.compose.material.icons.filled.Replay10
import androidx.compose.material.icons.filled.Search
import androidx.compose.material.icons.filled.Settings
import androidx.compose.material.icons.filled.SettingsRemote
import androidx.compose.material.icons.filled.Stop
import androidx.compose.material.icons.filled.Tv
import androidx.compose.material.icons.filled.VideoLibrary
import androidx.compose.material.icons.filled.VolumeDown
import androidx.compose.material.icons.filled.VolumeOff
import androidx.compose.material.icons.filled.VolumeUp
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilledIconButton
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.FilledTonalIconButton
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.IconButtonDefaults
import androidx.compose.material3.ListItem
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Slider
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.dynamicDarkColorScheme
import androidx.compose.material3.dynamicLightColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.core.content.ContextCompat

class MainActivity : ComponentActivity() {
    private val vm: TvViewModel by viewModels()

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        handleIntent(intent)
        setContent { AppTheme { App(vm) } }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        handleIntent(intent)
    }

    /** Vídeo compartilhado/aberto a partir de outro app: toca direto na TV. */
    private fun handleIntent(intent: Intent?) {
        val uri: Uri? = when (intent?.action) {
            Intent.ACTION_SEND ->
                if (Build.VERSION.SDK_INT >= 33) intent.getParcelableExtra(Intent.EXTRA_STREAM, Uri::class.java)
                else @Suppress("DEPRECATION") intent.getParcelableExtra<Uri>(Intent.EXTRA_STREAM)
            Intent.ACTION_VIEW -> intent.data
            else -> null
        }
        if (uri != null) {
            vm.playUri(uri)
            intent?.action = null
        }
    }
}

@Composable
fun AppTheme(content: @Composable () -> Unit) {
    val dark = isSystemInDarkTheme()
    val ctx = LocalContext.current
    val scheme = when {
        Build.VERSION.SDK_INT >= 31 && dark -> dynamicDarkColorScheme(ctx)
        Build.VERSION.SDK_INT >= 31 -> dynamicLightColorScheme(ctx)
        dark -> darkColorScheme()
        else -> lightColorScheme()
    }
    MaterialTheme(colorScheme = scheme, content = content)
}

private fun sizeText(bytes: Long): String = when {
    bytes <= 0 -> ""
    bytes >= 1L shl 30 -> "%.1f GB".format(bytes / (1L shl 30).toDouble())
    else -> "%.0f MB".format(bytes / (1L shl 20).toDouble())
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun App(vm: TvViewModel) {
    var tab by remember { mutableIntStateOf(0) }
    var showSearch by remember { mutableStateOf(false) }
    val snackbar = remember { SnackbarHostState() }

    LaunchedEffect(vm.message) {
        vm.message?.let {
            snackbar.showSnackbar(it)
            vm.message = null
        }
    }

    // notificações (Android 13+) para o aviso “Tocando na TV”
    val notifLauncher = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { }
    val ctx = LocalContext.current
    LaunchedEffect(Unit) {
        if (Build.VERSION.SDK_INT >= 33 &&
            ContextCompat.checkSelfPermission(ctx, Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED
        ) notifLauncher.launch(Manifest.permission.POST_NOTIFICATIONS)
        if (vm.tvIp == null) vm.search()
    }

    Scaffold(
        topBar = {
            TopAppBar(
                title = {
                    Column {
                        Text("Mídia na TV")
                        Text(
                            vm.tvName ?: "Nenhuma TV escolhida",
                            style = MaterialTheme.typography.bodySmall,
                            maxLines = 1, overflow = TextOverflow.Ellipsis,
                        )
                    }
                },
                actions = {
                    TextButton(onClick = { showSearch = true; vm.search() }) {
                        Icon(Icons.Filled.Tv, null)
                        Spacer(Modifier.width(6.dp))
                        Text(if (vm.tvIp == null) "Procurar TV" else "Trocar TV")
                    }
                },
            )
        },
        bottomBar = {
            Column {
                if (vm.nowPlaying != null) PlayerBar(vm)
                NavigationBar {
                    NavigationBarItem(
                        selected = tab == 0, onClick = { tab = 0 },
                        icon = { Icon(Icons.Filled.VideoLibrary, null) }, label = { Text("Vídeos") },
                    )
                    NavigationBarItem(
                        selected = tab == 1, onClick = { tab = 1 },
                        icon = { Icon(Icons.Filled.SettingsRemote, null) }, label = { Text("Controle") },
                    )
                }
            }
        },
        snackbarHost = { SnackbarHost(snackbar) },
    ) { pad ->
        Box(Modifier.padding(pad).fillMaxSize()) {
            if (tab == 0) VideosScreen(vm) else RemoteScreen(vm)
        }
    }

    if (showSearch || (vm.tvIp == null && vm.found.isNotEmpty())) {
        AlertDialog(
            onDismissRequest = { showSearch = false; vm.found.clear() },
            title = { Text("Escolha a TV") },
            text = {
                Column {
                    if (vm.searching) {
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            CircularProgressIndicator(Modifier.size(20.dp), strokeWidth = 2.dp)
                            Spacer(Modifier.width(12.dp))
                            Text("Procurando TVs no Wi‑Fi…")
                        }
                    } else if (vm.found.isEmpty()) {
                        Text("Nenhuma TV encontrada. Confira se ela está ligada e no mesmo Wi‑Fi do celular.")
                    }
                    vm.found.forEach { dev ->
                        ListItem(
                            headlineContent = { Text(dev.name) },
                            supportingContent = { Text(dev.host) },
                            leadingContent = { Icon(Icons.Filled.Tv, null) },
                            modifier = Modifier.clickable { vm.choose(dev); showSearch = false },
                        )
                    }
                }
            },
            confirmButton = {
                TextButton(onClick = { vm.search() }, enabled = !vm.searching) { Text("Procurar de novo") }
            },
            dismissButton = { TextButton(onClick = { showSearch = false; vm.found.clear() }) { Text("Fechar") } },
        )
    }
}

// =========================================================================== Vídeos
@Composable
fun VideosScreen(vm: TvViewModel) {
    val ctx = LocalContext.current
    val perms = if (Build.VERSION.SDK_INT >= 33) arrayOf(Manifest.permission.READ_MEDIA_VIDEO)
                else arrayOf(Manifest.permission.READ_EXTERNAL_STORAGE)
    fun granted() = perms.any { ContextCompat.checkSelfPermission(ctx, it) == PackageManager.PERMISSION_GRANTED } ||
        (Build.VERSION.SDK_INT >= 34 && ContextCompat.checkSelfPermission(
            ctx, Manifest.permission.READ_MEDIA_VISUAL_USER_SELECTED) == PackageManager.PERMISSION_GRANTED)

    var hasPerm by remember { mutableStateOf(granted()) }
    val permLauncher = rememberLauncherForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) {
        hasPerm = granted()
        if (hasPerm) vm.loadVideos()
    }
    val picker = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        if (uri != null) vm.playUri(uri)
    }
    LaunchedEffect(hasPerm) { if (hasPerm) vm.loadVideos() }

    LazyColumn(contentPadding = PaddingValues(bottom = 16.dp)) {
        item {
            Row(
                Modifier.fillMaxWidth().padding(16.dp),
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                FilledTonalButton(onClick = { picker.launch(arrayOf("video/*")) }) {
                    Icon(Icons.Filled.FolderOpen, null)
                    Spacer(Modifier.width(6.dp))
                    Text("Escolher arquivo")
                }
                if (!hasPerm) {
                    Button(onClick = {
                        val req = if (Build.VERSION.SDK_INT >= 34)
                            perms + Manifest.permission.READ_MEDIA_VISUAL_USER_SELECTED else perms
                        permLauncher.launch(req)
                    }) { Text("Mostrar meus vídeos") }
                }
            }
        }
        if (hasPerm && vm.videos.isEmpty()) {
            item {
                Text(
                    "Nenhum vídeo encontrado no celular. Use “Escolher arquivo” para pegar um da pasta Downloads, " +
                        "ou compartilhe um vídeo de outro app com o Mídia na TV.",
                    Modifier.padding(16.dp), style = MaterialTheme.typography.bodyMedium,
                )
            }
        }
        if (!hasPerm) {
            item {
                Text(
                    "Toque em ▶ ao lado de um vídeo e ele começa a tocar na TV. Dica: em qualquer app (Galeria, " +
                        "Arquivos), use Compartilhar › Mídia na TV.",
                    Modifier.padding(horizontal = 16.dp), style = MaterialTheme.typography.bodyMedium,
                )
            }
        }
        items(vm.videos, key = { it.uri.toString() }) { v ->
            val mins = v.durationMs / 60000
            ListItem(
                headlineContent = { Text(v.name, maxLines = 2, overflow = TextOverflow.Ellipsis) },
                supportingContent = {
                    Text(listOf(v.folder, if (mins > 0) "$mins min" else "", sizeText(v.size))
                        .filter { it.isNotEmpty() }.joinToString(" · "))
                },
                trailingContent = {
                    FilledIconButton(onClick = { vm.play(v) }) { Icon(Icons.Filled.PlayArrow, "Tocar na TV") }
                },
                modifier = Modifier.clickable { vm.play(v) },
            )
        }
    }
}

@Composable
fun PlayerBar(vm: TvViewModel) {
    var dragging by remember { mutableStateOf(false) }
    var dragValue by remember { mutableFloatStateOf(0f) }
    Surface(tonalElevation = 6.dp) {
        Column(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 8.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Icon(Icons.Filled.Tv, null)
                Spacer(Modifier.width(8.dp))
                Column(Modifier.weight(1f)) {
                    Text(vm.nowPlaying ?: "", maxLines = 1, overflow = TextOverflow.Ellipsis,
                        style = MaterialTheme.typography.titleSmall)
                    Text(
                        when (vm.playerState) {
                            "PLAYING" -> "Tocando na TV"
                            "PAUSED_PLAYBACK" -> "Pausado"
                            else -> "Carregando…"
                        },
                        style = MaterialTheme.typography.bodySmall,
                    )
                }
                IconButton(onClick = { vm.skip(-10) }) { Icon(Icons.Filled.Replay10, "Voltar 10 s") }
                FilledIconButton(onClick = { vm.togglePause() }) {
                    Icon(if (vm.playerState == "PAUSED_PLAYBACK") Icons.Filled.PlayArrow else Icons.Filled.Pause,
                        "Pausar / continuar")
                }
                IconButton(onClick = { vm.skip(30) }) { Icon(Icons.Filled.Forward30, "Avançar 30 s") }
                IconButton(onClick = { vm.stopPlayback() }) { Icon(Icons.Filled.Stop, "Parar") }
            }
            val dur = vm.duration.coerceAtLeast(1)
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(Dlna.hms(if (dragging) dragValue.toInt() else vm.position), style = MaterialTheme.typography.labelSmall)
                Slider(
                    value = (if (dragging) dragValue else vm.position.toFloat()).coerceIn(0f, dur.toFloat()),
                    onValueChange = { dragging = true; vm.seeking = true; dragValue = it },
                    onValueChangeFinished = { dragging = false; vm.seekTo(dragValue.toInt()) },
                    valueRange = 0f..dur.toFloat(),
                    modifier = Modifier.weight(1f).padding(horizontal = 8.dp),
                )
                Text(Dlna.hms(vm.duration), style = MaterialTheme.typography.labelSmall)
            }
        }
    }
}

// =========================================================================== Controle
@Composable
fun RemoteScreen(vm: TvViewModel) {
    Column(
        Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(16.dp),
    ) {
        if (!vm.remoteConnected) {
            Card {
                Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text("Controle remoto (TVs LG)", style = MaterialTheme.typography.titleMedium)
                    Text(
                        if (vm.paired) "A TV está desconectada. Ela está ligada?"
                        else "Toque em Conectar e aceite o pedido que aparece na tela da TV (só na primeira vez).",
                        style = MaterialTheme.typography.bodyMedium,
                    )
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        Button(onClick = { vm.connectRemote() }, enabled = !vm.pairing && vm.tvIp != null) {
                            if (vm.pairing) {
                                CircularProgressIndicator(Modifier.size(18.dp), strokeWidth = 2.dp)
                                Spacer(Modifier.width(8.dp))
                                Text("Aceite na TV…")
                            } else Text(if (vm.paired) "Reconectar" else "Conectar")
                        }
                        if (vm.paired) OutlinedButton(onClick = { vm.powerOn() }) {
                            Icon(Icons.Filled.PowerSettingsNew, null)
                            Spacer(Modifier.width(6.dp))
                            Text("Ligar a TV")
                        }
                    }
                }
            }
        }

        val enabled = vm.remoteConnected

        // ---- direcional
        Column(Modifier.fillMaxWidth(), horizontalAlignment = Alignment.CenterHorizontally,
            verticalArrangement = Arrangement.spacedBy(10.dp)) {
            Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                RoundKey(Icons.AutoMirrored.Filled.ArrowBack, "Voltar", enabled) { vm.button("BACK") }
                RoundKey(Icons.Filled.KeyboardArrowUp, "Cima", enabled) { vm.button("UP") }
                RoundKey(Icons.Filled.Home, "Início", enabled) { vm.button("HOME") }
            }
            Row(horizontalArrangement = Arrangement.spacedBy(10.dp), verticalAlignment = Alignment.CenterVertically) {
                RoundKey(Icons.Filled.KeyboardArrowLeft, "Esquerda", enabled) { vm.button("LEFT") }
                FilledIconButton(onClick = { vm.button("ENTER") }, enabled = enabled, modifier = Modifier.size(76.dp)) {
                    Text("OK", style = MaterialTheme.typography.titleLarge)
                }
                RoundKey(Icons.Filled.KeyboardArrowRight, "Direita", enabled) { vm.button("RIGHT") }
            }
            Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                RoundKey(Icons.Filled.Settings, "Configurações", enabled) { vm.button("MENU") }
                RoundKey(Icons.Filled.KeyboardArrowDown, "Baixo", enabled) { vm.button("DOWN") }
                RoundKey(Icons.Filled.Info, "Informações", enabled) { vm.button("INFO") }
            }
        }

        // ---- mídia
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceEvenly) {
            RoundKey(Icons.Filled.FastRewind, "Voltar", enabled, small = true) { vm.tv { it.media("rewind") } }
            RoundKey(Icons.Filled.PlayArrow, "Play", enabled, small = true) { vm.tv { it.media("play") } }
            RoundKey(Icons.Filled.Pause, "Pausar", enabled, small = true) { vm.tv { it.media("pause") } }
            RoundKey(Icons.Filled.Stop, "Parar", enabled, small = true) { vm.tv { it.media("stop") } }
            RoundKey(Icons.Filled.FastForward, "Avançar", enabled, small = true) { vm.tv { it.media("fastForward") } }
        }

        // ---- volume e canal
        Card {
            Column(Modifier.padding(12.dp)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text("Volume", Modifier.weight(1f), style = MaterialTheme.typography.titleSmall)
                    Text(vm.volume?.let { if (it.second) "mudo" else "${it.first}" } ?: "—")
                    Spacer(Modifier.width(8.dp))
                    IconButton(onClick = { vm.tv(refreshVolume = true) { tv -> tv.setMute(!(vm.volume?.second ?: false)) } },
                        enabled = enabled) { Icon(Icons.Filled.VolumeOff, "Mudo") }
                    FilledTonalIconButton(onClick = { vm.tv(refreshVolume = true) { it.volumeDown() } },
                        enabled = enabled) { Icon(Icons.Filled.VolumeDown, "Diminuir") }
                    FilledTonalIconButton(onClick = { vm.tv(refreshVolume = true) { it.volumeUp() } },
                        enabled = enabled) { Icon(Icons.Filled.VolumeUp, "Aumentar") }
                }
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text("Canal", Modifier.weight(1f), style = MaterialTheme.typography.titleSmall)
                    FilledTonalIconButton(onClick = { vm.tv { it.channelDown() } }, enabled = enabled) {
                        Icon(Icons.Filled.KeyboardArrowDown, "Canal anterior")
                    }
                    FilledTonalIconButton(onClick = { vm.tv { it.channelUp() } }, enabled = enabled) {
                        Icon(Icons.Filled.KeyboardArrowUp, "Próximo canal")
                    }
                }
            }
        }

        // ---- apps e entradas
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            PickerButton("Apps", Icons.Filled.Apps, vm.apps, enabled) { id -> vm.tv { it.launch(id) } }
            PickerButton("Entrada", Icons.Filled.Input, vm.inputs, enabled) { id -> vm.tv { it.setInput(id) } }
        }

        // ---- texto e mensagem
        var text by remember { mutableStateOf("") }
        OutlinedTextField(
            value = text, onValueChange = { text = it }, enabled = enabled, singleLine = true,
            label = { Text("Digitar na TV (busca, senha…)") },
            trailingIcon = {
                IconButton(onClick = { val t = text; text = ""; vm.tv { it.sendText(t) } }, enabled = enabled) {
                    Icon(Icons.AutoMirrored.Filled.Send, "Enviar")
                }
            },
            modifier = Modifier.fillMaxWidth(),
        )
        var toast by remember { mutableStateOf("") }
        OutlinedTextField(
            value = toast, onValueChange = { toast = it }, enabled = enabled, singleLine = true,
            label = { Text("Mostrar mensagem na tela da TV") },
            trailingIcon = {
                IconButton(onClick = {
                    val t = toast
                    toast = ""
                    if (t.isNotBlank()) vm.tv(ok = "Mensagem enviada") { it.toast(t) }
                }, enabled = enabled) { Icon(Icons.AutoMirrored.Filled.Send, "Enviar") }
            },
            modifier = Modifier.fillMaxWidth(),
        )

        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            OutlinedButton(onClick = { vm.tv(ok = "TV desligada") { it.powerOff() } }, enabled = enabled) {
                Icon(Icons.Filled.PowerSettingsNew, null)
                Spacer(Modifier.width(6.dp))
                Text("Desligar a TV")
            }
            if (vm.paired) TextButton(onClick = { vm.forgetRemote() }) { Text("Esquecer TV") }
        }
        Spacer(Modifier.height(8.dp))
    }
}

@Composable
fun RoundKey(icon: ImageVector, desc: String, enabled: Boolean, small: Boolean = false, onClick: () -> Unit) {
    FilledTonalIconButton(
        onClick = onClick, enabled = enabled, shape = CircleShape,
        colors = IconButtonDefaults.filledTonalIconButtonColors(),
        modifier = Modifier.size(if (small) 52.dp else 64.dp),
    ) { Icon(icon, desc) }
}

@Composable
fun PickerButton(
    label: String, icon: ImageVector, options: List<Pair<String, String>>, enabled: Boolean,
    onPick: (String) -> Unit,
) {
    var open by remember { mutableStateOf(false) }
    Box {
        FilledTonalButton(onClick = { open = true }, enabled = enabled && options.isNotEmpty()) {
            Icon(icon, null)
            Spacer(Modifier.width(6.dp))
            Text(label)
        }
        DropdownMenu(expanded = open, onDismissRequest = { open = false }) {
            options.forEach { (id, title) ->
                DropdownMenuItem(text = { Text(title) }, onClick = { open = false; onPick(id) })
            }
        }
    }
}
