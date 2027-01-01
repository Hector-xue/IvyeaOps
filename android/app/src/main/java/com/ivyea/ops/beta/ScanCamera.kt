package com.ivyea.ops.beta

import android.content.pm.PackageManager
import androidx.activity.compose.BackHandler
import androidx.compose.animation.core.*
import androidx.compose.foundation.*
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.*
import androidx.compose.ui.graphics.drawscope.*
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.lifecycle.compose.LifecycleResumeEffect
import com.google.zxing.BarcodeFormat
import com.journeyapps.barcodescanner.*
import kotlinx.coroutines.delay

private val Glow = Color(0xff97f3ce)
internal val Night = Color(0xff0c2420)

@Composable
internal fun ScanCamera(onCode: (String) -> Unit, album: () -> Unit, dismiss: () -> Unit) {
    BackHandler { dismiss() }
    val context = LocalContext.current
    val hasFlash = remember(context) { context.packageManager.hasSystemFeature(PackageManager.FEATURE_CAMERA_FLASH) }
    var torch by remember { mutableStateOf(false) }
    var ready by remember { mutableStateOf(false) }
    var failed by remember { mutableStateOf(false) }
    var active by remember { mutableStateOf(false) }
    val currentCode by rememberUpdatedState(onCode)
    val view = remember(context) {
        BarcodeView(context).apply {
            setUseTextureView(true)
            setMarginFraction(0.10)
            setDecoderFactory(DefaultDecoderFactory(listOf(BarcodeFormat.QR_CODE)))
            addStateListener(object : CameraPreview.StateListener {
                override fun previewSized() = Unit
                override fun previewStarted() { if (active) ready = true }
                override fun previewStopped() { ready = false }
                override fun cameraClosed() = Unit
                override fun cameraError(error: Exception) { if (active) failed = true }
            })
        }
    }
    LifecycleResumeEffect(view, failed) {
        if (!failed) {
            active = true
            try {
                view.decodeSingle { result ->
                    val raw = result?.text
                    if (active && !raw.isNullOrBlank()) {
                        active = false
                        currentCode(raw)
                    }
                }
                view.resume()
            } catch (_: Exception) { failed = true }
        }
        onPauseOrDispose {
            active = false
            torch = false
            ready = false
            view.stopDecoding()
            view.setTorch(false)
            view.pause()
        }
    }
    LaunchedEffect(active, ready) {
        if (active && !ready) { delay(8_000); if (!ready && active) failed = true }
    }
    BoxWithConstraints(Modifier.fillMaxSize().background(Night)) {
        val compact = maxHeight < 410.dp
        Column(
            Modifier.fillMaxSize().background(Brush.verticalGradient(listOf(Night, Color(0xff173831), Night))),
            horizontalAlignment = Alignment.CenterHorizontally
        ) {
            if (!compact) {
                Spacer(Modifier.height(28.dp))
                Text("对准工作台二维码", fontSize = 21.sp, fontWeight = FontWeight.Bold, color = Color.White)
                Text("网页「扫码访问」或电脑端「手机配对」", Modifier.padding(top = 7.dp, bottom = 22.dp),
                    fontSize = 14.sp, color = Color(0xffb1cec5))
            }
            Box(Modifier.weight(1f).fillMaxWidth().padding(horizontal = if (compact) 0.dp else 16.dp)
                .border(1.dp, Color.White.copy(alpha = .13f), RoundedCornerShape(26.dp))
                .background(Color(0xff0c1a18), RoundedCornerShape(26.dp))
                .clip(RoundedCornerShape(26.dp)), contentAlignment = Alignment.Center) {
                if (failed) {
                    Column(Modifier.verticalScroll(rememberScrollState()).padding(14.dp), horizontalAlignment = Alignment.CenterHorizontally) {
                        Icon(Icons.Outlined.NoPhotography, null, tint = Glow, modifier = Modifier.size(36.dp))
                        Text("相机暂时不可用", Modifier.padding(vertical = 12.dp), color = Color.White)
                        OutlinedButton({ failed = false }) { Text("重试相机", color = Glow) }
                    }
                } else {
                    AndroidView(factory = { view }, modifier = Modifier.fillMaxSize())
                    FocusFrame()
                    if (!ready) CircularProgressIndicator(Modifier.size(30.dp), color = Glow, strokeWidth = 2.dp)
                }
            }
            if (!compact) {
                Text("识别后请核对工作台地址", Modifier.padding(top = 18.dp), color = Color(0xffb1cec5), fontSize = 13.sp)
            }
            Row(Modifier.fillMaxWidth().padding(vertical = if (compact) 4.dp else 22.dp),
                horizontalArrangement = Arrangement.SpaceEvenly) {
                ScanControl(Icons.Outlined.PhotoLibrary, "从相册选择", album)
                ScanControl(if (torch) Icons.Outlined.FlashlightOff else Icons.Outlined.FlashlightOn,
                    if (torch) "关闭手电筒" else "打开手电筒", {
                        torch = !torch
                        view.setTorch(torch)
                    }, enabled = hasFlash && ready && !failed, selected = torch)
                ScanControl(Icons.Outlined.Close, "关闭扫描", dismiss)
            }
        }
    }
}

@Composable
private fun ScanControl(icon: ImageVector, label: String, click: () -> Unit, enabled: Boolean = true, selected: Boolean = false) {
    val ink = if (enabled) Color.White else Color.White.copy(alpha = .48f)
    Column(Modifier.widthIn(min = 86.dp).clickable(enabled = enabled, onClick = click).padding(4.dp),
        horizontalAlignment = Alignment.CenterHorizontally) {
        Box(Modifier.size(48.dp).background(if (selected) Glow else Color.White.copy(alpha = .11f), CircleShape),
            contentAlignment = Alignment.Center) {
            Icon(icon, null, tint = if (selected) Night else ink, modifier = Modifier.size(23.dp))
        }
        Text(label, color = ink, fontSize = 12.sp, modifier = Modifier.padding(top = 6.dp))
    }
}

@Composable
private fun FocusFrame() {
    val motion = rememberInfiniteTransition(label = "finder")
    val progress = motion.animateFloat(.08f, .92f, infiniteRepeatable(tween(1900), RepeatMode.Reverse), label = "scan")
    Canvas(Modifier.fillMaxSize()) {
        val side = size.minDimension * .8f
        val x = (size.width - side) / 2
        val y = (size.height - side) / 2
        clipRect(x, y, x + side, y + side, ClipOp.Difference) { drawRect(Color(0x9805100d)) }
        repeat(4) { n ->
            rotate(90f * n) {
                val edge = side * .10f
                val radius = edge * .46f
                val stroke = 3.dp.toPx()
                val path = Path().apply {
                    moveTo(x, y + edge)
                    lineTo(x, y + radius)
                    quadraticBezierTo(x, y, x + radius, y)
                    lineTo(x + edge, y)
                }
                drawPath(path, Glow, style = Stroke(stroke, cap = StrokeCap.Round))
            }
        }
        val line = y + side * progress.value
        val beam = Brush.horizontalGradient(listOf(Color.Transparent, Glow, Color.Transparent), x, x + side)
        drawLine(beam, Offset(x, line), Offset(x + side, line), 2.dp.toPx())
    }
}
