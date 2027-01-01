package com.ivyea.ops.beta

import android.content.ContentResolver
import android.graphics.BitmapFactory
import android.net.Uri
import com.google.zxing.BinaryBitmap
import com.google.zxing.DecodeHintType
import com.google.zxing.LuminanceSource
import com.google.zxing.RGBLuminanceSource
import com.google.zxing.ReaderException
import com.google.zxing.common.HybridBinarizer
import com.google.zxing.qrcode.QRCodeReader
import java.io.FilterInputStream
import java.io.InputStream

// Some document providers stream files with no reported size. Cap both encoded
// bytes and decoded pixels, and never retain the URI or write a copy to disk.
private class BoundedImage(stream: InputStream) : FilterInputStream(stream) {
    private var left = 24 * 1024 * 1024
    override fun read(): Int {
        require(left > 0)
        return super.read().also { if (it >= 0) left-- }
    }
    override fun read(buffer: ByteArray, offset: Int, length: Int): Int {
        require(left > 0)
        return super.read(buffer, offset, minOf(left, length)).also { if (it > 0) left -= it }
    }
    override fun skip(n: Long): Long {
        require(left > 0)
        return super.skip(minOf(left.toLong(), n)).also { left -= it.toInt() }
    }
}

internal fun decodePairImage(resolver: ContentResolver, uri: Uri): String {
    require(uri.scheme == ContentResolver.SCHEME_CONTENT)
    fun read(options: BitmapFactory.Options) = BoundedImage(requireNotNull(resolver.openInputStream(uri))).use {
        BitmapFactory.decodeStream(it, null, options)
    }
    val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
    read(bounds)
    val w = bounds.outWidth
    val h = bounds.outHeight
    require(w in 32..32768 && h in 32..32768)
    var sample = 1
    while (maxOf(w,h) / sample > 2560 || (w / sample).toLong() * (h / sample) > 3_200_000L) sample *= 2
    val bitmap = requireNotNull(read(BitmapFactory.Options().apply {
        inSampleSize = sample
        inPreferredConfig = android.graphics.Bitmap.Config.RGB_565
    }))
    val source = try {
        val width = bitmap.width
        val height = bitmap.height
        require(width.toLong() * height <= 3_220_000L)
        val pixels = IntArray(width * height)
        bitmap.getPixels(pixels, 0, width, 0, 0, width, height)
        RGBLuminanceSource(width, height, pixels)
    } finally {
        bitmap.recycle()
    }
    val hints = mapOf(DecodeHintType.TRY_HARDER to true)
    fun readCode(region: LuminanceSource): String? {
        val reader = QRCodeReader()
        for (plane in listOf(region, region.invert())) {
            try {
                val result = reader.decode(BinaryBitmap(HybridBinarizer(plane)), hints)
                return result.text.takeIf { it.isNotBlank() && it.length <= 4096 }
            } catch (_: ReaderException) {
                // A screen capture can have a dark background or other content.
            }
        }
        return null
    }
    // QR finder patterns account for rotation. Try the entire screenshot first,
    // then overlapping square regions to isolate the code from other panels.
    readCode(source)?.let { return it }
    val side = minOf(source.width, source.height)
    val excess = maxOf(source.width, source.height) - side
    if (excess > 0) {
        for (offset in listOf(excess / 2, 0, excess)) {
            val x = if (source.width > side) offset else 0
            val y = if (source.height > side) offset else 0
            readCode(source.crop(x, y, side, side))?.let { return it }
        }
    }
    throw IllegalArgumentException("没有识别到二维码")
}
