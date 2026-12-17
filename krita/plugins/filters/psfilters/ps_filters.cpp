/*
 *  SPDX-License-Identifier: GPL-2.0-or-later
 */
#include "ps_filters.h"

#include <QByteArray>
#include <QCoreApplication>
#include <QCryptographicHash>
#include <QHash>
#include <QMutex>
#include <QMutexLocker>
#include <QSharedPointer>
#include <QStringList>
#include <QVector>

#include <kpluginfactory.h>

#include <KoColorModelStandardIds.h>
#include <KoColorSpace.h>
#include <KoColorTransformation.h>

#include <filter/kis_filter_category_ids.h>
#include <filter/kis_filter_configuration.h>
#include <filter/kis_filter_registry.h>

#include "ps_kernels.h"
#include "ps_cameraraw.h"
#include "ps_axis_lock.h"

#include <KoColorProfile.h>
#include <KoUpdater.h>
#include <kis_config.h>
#include <kis_default_bounds_base.h>
#include <kis_paint_device.h>

#include <QAtomicPointer>
#include <QElapsedTimer>
#include <QFile>
#include <QTimer>
#include <QMetaObject>
#include <QPointer>

#ifdef Q_OS_WIN
#include "ps_cameraraw_d3d11.h"
#include <mutex>
#endif

K_PLUGIN_FACTORY_WITH_JSON(KritaPsFiltersFactory, "kritapsfilters.json", registerPlugin<KritaPsFilters>();)

/// Read by the ps_tools Python plugin: QApplication.instance().property(
/// "ps_tools_engine"). This plugin is only built together with the engine
/// patches (krita/patches), so the value also says which of them are in:
///   1 = C++ filters + native masks on pass-through groups
///   2 = + Blend If in the compositing engine (patches/0002) and filter
///       layers that redraw by themselves after a scripted setFilter() (0003)
///   3 = + Photoshop clipping masks in the engine: "inherit alpha" clips to
///       the base below, the stack is composited on its own (0004), and PSD
///       files keep clipping and Blend If (0005)
///   4 = + Shift + drag axis lock of the brush in C++ (ps_axis_lock.cpp)
///   5 = + clipping to Pass Through groups: a pass-through group that is a
///       clipping base or is clipped is drawn isolated, like in Photoshop
///       (0009); new groups are Pass Through (0008)
///   6 = + FilterMask.setFilter() from scripts redraws the image (0011), the
///       Camera Raw Filter (pscameraraw)
///   7 = + refresh strokes (0016): FilterLayer/FilterMask.setFilter(),
///       Node.setOpacity() and Node.setVisible() redraw the node with Instant
///       Preview and whole frames; Node.refresh(); Document.isIdle() (an idle
///       test that does not throw away the Instant Preview planes)
///   8 = + Node.setInheritAlpha() redraws, clipping from the Layers docker
///       as a refresh stroke; .kra / .psd read and written on all cores (0017)
///   9 = + the graphics card previews a top adjustment layer being changed
///       from a script (FilterLayer.setFilter, Node.setOpacity) (0018)
///  10 = + Camera Raw on the GPU (Direct3D 11 compute shaders, Windows;
///       ps_cameraraw_d3d11.h), the CPU when there is no GPU
///  11 = + the Photoshop Layers panel and layer commands in C++ (0019): the
///       layer mask is a second thumbnail in its layer's row, clipping is
///       drawn like Photoshop (arrow, underlined base), Alt+click between
///       layers / Ctrl+Alt+G = Create / Release Clipping Mask, clipping
///       follows moved and new layers in the same undo step, Ctrl+G groups
///       whole clipping stacks; filters and adjustments work on masks (as
///       grayscale), an image pasted into a mask keeps its gray levels, a
///       mask on a "Copy" adjustment layer composites as Normal
///  12 = + Blend If is a property of the layer (0020): Gray, Red, Green and
///       Blue at once like Photoshop, saved in .kra (layer attribute
///       "ps-blend-if") and PSD (all blending ranges), Node.psBlendIf() /
///       setPsBlendIf(); "Blend If (...)" masks of older .kra files are
///       turned into the property when the file is opened
///  13 = + Density and Feather of a layer mask (0020): node properties
///       "ps-mask-density" / "ps-mask-feather" of a transparency mask, applied
///       live while the layer is drawn, saved in .kra; Node.psMaskDensity() /
///       psMaskFeather() / setPsMaskDensity() / setPsMaskFeather()
///  14 = + the graphics card preview (0018) also takes an adjustment layer
///       with a white (untouched) layer mask, so new adjustment layers get
///       one like in Photoshop and keep the smooth preview; layer + mask in
///       one undo step (Node.psAddChildNodeWithMask); PSD files keep a
///       mask's Density, Feather and "disabled" state (0021)
///  15 = + Layers panel rows like Photoshop: groups with an expand arrow and
///       a folder (no thumbnail), adjustment / fill layers with an icon of
///       their kind (Node.setPsAdjustmentKind, saved in .kra), "Normal" for
///       an adjustment layer's Copy, no type icons; Clear leaves adjustment /
///       fill layers alone; Color Sampler: "Current & Below" and its options
///       in the tool bar (KisPaintopBox::psUpdateToolOptionsBar) (0022)
///  16 = + adjustment layers "in place" like Photoshop: a pixel-by-pixel
///       adjustment filters the image while it is composited, no copy of
///       the image per layer (kis_ps_adjustment_inplace.h); a brush's
///       sampling shortcut follows the Color Sampler's Sample setting (0023)
///  17 = + Object Selection Tool (KisToolSelectObject, GrabCut in
///       KisGraphCut.h) and Content-Aware Fill (action ps_content_aware_fill,
///       a button of the selection actions bar; KisContentAwareFill.h) (0024)
///  18 = painting under adjustment layers: the image under the active layer
///       is kept between strokes (psBelowCache in kis_async_merger.cpp) and
///       colour adjustments one over another are applied in one pass
///       (psFusedAdjustments) (0025)
///  19 = Spot Healing Brush (KisToolSpotHealing, Sample Current Layer /
///       Current & Below / All Layers; KisPsContentAwareFillJob), Clone and
///       Healing brush "Clone From Current & Below" (duplicate paintop) (0026),
///       Quick Selection Tool (KisToolSelectQuick, KisGraphCut::quickSelect)
///       and Select and Mask (action ps_select_and_mask, KisPsRefineEdge) (0027)
///  20 = Content-Aware Fill / Spot Healing with LaMa (KisPsAiInpaint, ONNX
///       Runtime loaded at run time), else the better of PatchMatch and the
///       dominant-offsets graph cut; layers added on top of the last changed
///       one reuse the image under them (psBelowCache through) (0028)
///  21 = AI fill at any size on the GPU (DirectML), seamless colour and
///       grain (0030); Object Selection lasso, Edit > Remove, crop snapping
///       to layer edges; showing / hiding a layer updates the canvas at
///       once (0031)
///  22 = AI fill sized by the hole (no streaks on big objects), the fine
///       detail from the photo's own patches; Current & Below sampling
///       renders what neighbourhood filters need (0033)
///  23 = Content-Aware Fill and Remove: what the layer and the ones under
///       it show (Edit > Content-Aware Fill Sample), on a new layer (0034)
///  24 = the AI fill's detail from patches found coarse to fine (sharp
///       texture on big areas: carpet, grass), guided by the network's
///       edges (0035)
///  25 = (RORem for Content-Aware Fill / Remove - replaced by 26) (0036)
///  26 = Generative Fill (action ps_generative_fill, the selection bar): an
///       SDXL inpainting model (RealVisXL V4.0) with a prompt on the
///       graphics card, the result on a new layer; downloaded the first time
///       Krita starts (plugin: ai_models.py); Content-Aware Fill and Remove
///       LaMa again (fast) (0038)
static const int PS_TOOLS_ENGINE_LEVEL = 26;

namespace {
void watchCameraRawGpuSetting();
}

KritaPsFilters::KritaPsFilters(QObject *parent, const QVariantList &)
    : QObject(parent)
{
    if (QCoreApplication::instance()) {
        QCoreApplication::instance()->setProperty("ps_tools_engine", PS_TOOLS_ENGINE_LEVEL);
        // Shift + drag axis lock: one cheap C++ filter instead of a Python one
        // that would see every event of the application (see ps_axis_lock.h)
        static PsAxisLock *axisLock = nullptr;
        if (!axisLock) {
            axisLock = new PsAxisLock(QCoreApplication::instance());
            QCoreApplication::instance()->installEventFilter(axisLock);
        }
        watchCameraRawGpuSetting();
    }
    KisFilterRegistry::instance()->add(KisFilterSP(new KisFilterPsColorLookup()));
    KisFilterRegistry::instance()->add(KisFilterSP(new KisFilterPsSelectiveColor()));
    KisFilterRegistry::instance()->add(KisFilterSP(new KisFilterPsBlendIf()));
    KisFilterRegistry::instance()->add(KisFilterSP(new KisFilterPsCameraRaw()));
}

KritaPsFilters::~KritaPsFilters()
{
}

namespace {

enum Layout {
    BgrU8,          // Krita's integer RGB spaces are stored B, G, R, A
    BgrU16,
    RgbF16,         // the float ones R, G, B, A
    RgbF32,
    Other           // anything else goes through 16-bit RGBA
};

Layout layoutOf(const KoColorSpace *cs)
{
    if (cs->colorModelId() != RGBAColorModelID) return Other;
    const KoID depth = cs->colorDepthId();
    if (depth == Integer8BitsColorDepthID && cs->pixelSize() == 4) return BgrU8;
    if (depth == Integer16BitsColorDepthID && cs->pixelSize() == 8) return BgrU16;
    if (depth == Float16BitsColorDepthID && cs->pixelSize() == 8) return RgbF16;
    if (depth == Float32BitsColorDepthID && cs->pixelSize() == 16) return RgbF32;
    return Other;
}

/// Changes the colour of the pixels, never their alpha.
/// Op: void operator()(float rgb[3]) const - normalised values, in place.
template<typename Op>
class PsColorTransformation : public KoColorTransformation
{
public:
    PsColorTransformation(const KoColorSpace *cs, const Op &op)
        : m_cs(cs), m_layout(layoutOf(cs)), m_op(op)
    {
    }

    void transform(const quint8 *src, quint8 *dst, qint32 nPixels) const override
    {
        if (nPixels <= 0) return;
        switch (m_layout) {
        case BgrU8:
            ps::runColor<quint8>(src, dst, nPixels, 2, 1, 0, 3, m_op);
            return;
        case BgrU16:
            ps::runColor<quint16>(src, dst, nPixels, 2, 1, 0, 3, m_op);
            return;
        case RgbF16:
            ps::runColor<ps::Half>(src, dst, nPixels, 0, 1, 2, 3, m_op);
            return;
        case RgbF32:
            ps::runColor<float>(src, dst, nPixels, 0, 1, 2, 3, m_op);
            return;
        case Other:
            break;
        }
        // CMYK, Lab, grayscale...: adjust a 16-bit RGB version of the pixels
        m_buffer.resize(nPixels * 8);
        m_cs->toRgbA16(src, m_buffer.data(), nPixels);
        ps::runColor<quint16>(m_buffer.constData(), m_buffer.data(), nPixels, 2, 1, 0, 3, m_op);
        m_cs->fromRgbA16(m_buffer.constData(), dst, nPixels);
    }

private:
    const KoColorSpace *m_cs;
    Layout m_layout;
    Op m_op;
    mutable QVector<quint8> m_buffer;        // one transformation object per thread
};

/// Multiplies the alpha of the pixels, never changes their colour.
/// Op: float operator()(const float rgb[3]) const - the opacity factor 0..1.
template<typename Op>
class PsAlphaTransformation : public KoColorTransformation
{
public:
    PsAlphaTransformation(const KoColorSpace *cs, const Op &op)
        : m_cs(cs), m_layout(layoutOf(cs)), m_op(op)
    {
    }

    void transform(const quint8 *src, quint8 *dst, qint32 nPixels) const override
    {
        if (nPixels <= 0) return;
        switch (m_layout) {
        case BgrU8:
            ps::runAlpha<quint8>(src, dst, nPixels, 2, 1, 0, 3, m_op);
            return;
        case BgrU16:
            ps::runAlpha<quint16>(src, dst, nPixels, 2, 1, 0, 3, m_op);
            return;
        case RgbF16:
            ps::runAlpha<ps::Half>(src, dst, nPixels, 0, 1, 2, 3, m_op);
            return;
        case RgbF32:
            ps::runAlpha<float>(src, dst, nPixels, 0, 1, 2, 3, m_op);
            return;
        case Other:
            break;
        }
        const int pixelSize = m_cs->pixelSize();
        m_buffer.resize(nPixels * 8);
        m_cs->toRgbA16(src, m_buffer.data(), nPixels);
        if (src != dst) memcpy(dst, src, size_t(nPixels) * pixelSize);
        const quint16 *p = reinterpret_cast<const quint16 *>(m_buffer.constData());
        for (int i = 0; i < nPixels; i++, p += 4) {
            if (p[3] == 0) continue;
            const float rgb[3] = {p[2] / 65535.0f, p[1] / 65535.0f, p[0] / 65535.0f};
            const float f = m_op(rgb);
            if (f < 1.0f) {
                quint8 *pixel = dst + i * pixelSize;
                m_cs->setOpacity(pixel, m_cs->opacityF(pixel) * qreal(f), 1);
            }
        }
    }

private:
    const KoColorSpace *m_cs;
    Layout m_layout;
    Op m_op;
    mutable QVector<quint8> m_buffer;
};

struct LutOp {
    QSharedPointer<const ps::Lut> lut;
    bool linear;
    void operator()(float *rgb) const { ps::applyLut(*lut, rgb, linear); }
};

struct SelectiveColorOp {
    ps::SelectiveColor settings;
    void operator()(float *rgb) const { ps::selectiveColor(settings, rgb); }
};

struct BlendIfOp {
    ps::BlendIf settings;
    float operator()(const float *rgb) const { return ps::blendIfFactor(settings, rgb); }
};

/// Used when the configuration is empty or broken: pixels pass unchanged.
class PsIdentityTransformation : public KoColorTransformation
{
public:
    explicit PsIdentityTransformation(const KoColorSpace *cs) : m_pixelSize(cs->pixelSize()) {}

    void transform(const quint8 *src, quint8 *dst, qint32 nPixels) const override
    {
        if (src != dst && nPixels > 0) memcpy(dst, src, size_t(nPixels) * m_pixelSize);
    }

private:
    int m_pixelSize;
};

// ---- parsed LUTs, shared between threads and filter invocations
typedef QSharedPointer<const ps::Lut> LutSP;

LutSP lutFromConfig(const KisFilterConfigurationSP config)
{
    static QMutex mutex;
    static QHash<QByteArray, LutSP> cache;
    static QList<QByteArray> order;

    if (!config) return LutSP();

    // "lut_id" (set by the ps_tools plugin: a hash of the table) finds a
    // parsed table without decoding the - possibly megabytes long - text
    // again for every tile that is rendered
    const QString id = config->getString("lut_id");
    QByteArray idKey;
    if (!id.isEmpty()) {
        idKey = QByteArray("id:");
        idKey.append(id.toLatin1());
        QMutexLocker l(&mutex);
        QHash<QByteArray, LutSP>::const_iterator it = cache.constFind(idKey);
        if (it != cache.constEnd()) return it.value();
    }

    const QVariant value = config->getProperty("lut");
    QByteArray packed = value.toByteArray();
    if (value.type() == QVariant::String) {
        packed = QByteArray::fromBase64(value.toString().toLatin1());
    }
    if (packed.isEmpty()) return LutSP();

    const QByteArray key = idKey.isEmpty() ? QCryptographicHash::hash(packed, QCryptographicHash::Sha1)
                                           : idKey;
    {
        QMutexLocker l(&mutex);
        QHash<QByteArray, LutSP>::const_iterator it = cache.constFind(key);
        if (it != cache.constEnd()) return it.value();
    }

    const QByteArray raw = qUncompress(packed);
    QSharedPointer<ps::Lut> lut(new ps::Lut());
    LutSP result;
    if (!raw.isEmpty() &&
        ps::parseLut(reinterpret_cast<const uint8_t *>(raw.constData()), size_t(raw.size()), *lut)) {
        result = lut;
    }

    QMutexLocker l(&mutex);
    cache.insert(key, result);              // failures are remembered too
    order.append(key);
    while (order.size() > 8) cache.remove(order.takeFirst());
    return result;
}

} // namespace

// ----------------------------------------------------------- Color Lookup
KisFilterPsColorLookup::KisFilterPsColorLookup()
    : KisColorTransformationFilter(id(), FiltersCategoryAdjustId, i18n("Color Lookup (PS)"))
{
    setColorSpaceIndependence(FULLY_INDEPENDENT);
    setSupportsPainting(false);
    setSupportsAdjustmentLayers(true);
    setShowConfigurationWidget(false);
    setSupportsLevelOfDetail(true);
}

KoColorTransformation *KisFilterPsColorLookup::createTransformation(const KoColorSpace *cs, const KisFilterConfigurationSP config) const
{
    const LutSP lut = lutFromConfig(config);
    if (!lut) return new PsIdentityTransformation(cs);
    LutOp op;
    op.lut = lut;
    op.linear = config->getBool("linear", false);
    return new PsColorTransformation<LutOp>(cs, op);
}

// -------------------------------------------------------- Selective Color
KisFilterPsSelectiveColor::KisFilterPsSelectiveColor()
    : KisColorTransformationFilter(id(), FiltersCategoryAdjustId, i18n("Selective Color (PS)"))
{
    setColorSpaceIndependence(FULLY_INDEPENDENT);
    setSupportsPainting(false);
    setSupportsAdjustmentLayers(true);
    setShowConfigurationWidget(false);
    setSupportsLevelOfDetail(true);
}

KoColorTransformation *KisFilterPsSelectiveColor::createTransformation(const KoColorSpace *cs, const KisFilterConfigurationSP config) const
{
    float values[36];
    for (int i = 0; i < 36; i++) values[i] = 0.0f;
    bool relative = true;
    if (config) {
        const QStringList parts = config->getString("values").split(',');
        for (int i = 0; i < 36 && i < parts.size(); i++) {
            bool ok = false;
            const float v = parts[i].trimmed().toFloat(&ok);
            if (ok) values[i] = v / 100.0f;            // percent
        }
        relative = config->getBool("relative", true);
    }
    ps::SelectiveColor s;
    s.set(values, relative);
    if (!s.any) return new PsIdentityTransformation(cs);
    SelectiveColorOp op;
    op.settings = s;
    return new PsColorTransformation<SelectiveColorOp>(cs, op);
}

// ---------------------------------------------------------------- Blend If
KisFilterPsBlendIf::KisFilterPsBlendIf()
    : KisColorTransformationFilter(id(), FiltersCategoryOtherId, i18n("Blend If: This Layer (PS)"))
{
    setColorSpaceIndependence(FULLY_INDEPENDENT);
    setSupportsPainting(false);
    setSupportsAdjustmentLayers(true);
    setShowConfigurationWidget(false);
    setSupportsLevelOfDetail(true);
}

KoColorTransformation *KisFilterPsBlendIf::createTransformation(const KoColorSpace *cs, const KisFilterConfigurationSP config) const
{
    ps::BlendIf b;
    if (config) {
        b.channel = qBound(0, config->getInt("channel", 0), 3);
        b.b0 = float(qBound(0, config->getInt("black0", 0), 255));
        b.b1 = float(qBound(0, config->getInt("black1", 0), 255));
        b.w0 = float(qBound(0, config->getInt("white0", 255), 255));
        b.w1 = float(qBound(0, config->getInt("white1", 255), 255));
        if (b.b1 < b.b0) b.b1 = b.b0;
        if (b.w1 < b.w0) b.w1 = b.w0;
    }
    if (b.neutral()) return new PsIdentityTransformation(cs);
    BlendIfOp op;
    op.settings = b;
    return new PsAlphaTransformation<BlendIfOp>(cs, op);
}

// --------------------------------------------------------- Camera Raw
namespace {

ps::cr::Settings cameraRawSettings(const KisFilterConfigurationSP config)
{
    ps::cr::Settings s;
    if (!config) return s;
    int count = 0;
    const char *const *names = ps::cr::settingNames(count);
    for (int i = 0; i < count; i++) {
        QVariant v;
        if (config->getProperty(QString::fromLatin1(names[i]), v) && v.isValid()) {
            bool ok = false;
            const float f = v.toFloat(&ok);
            if (ok) ps::cr::setValue(s, names[i], f);
        }
    }
    const char *const *curves = ps::cr::curveNames(count);
    for (int i = 0; i < count; i++) {
        const QString text = config->getString(QString::fromLatin1(curves[i]));
        if (!text.isEmpty()) ps::cr::setCurve(s, curves[i], text.toStdString());
    }
    return s;
}

/// Pixels of a colour space <-> the kernel's planes (linear light).
class CameraRawPixels
{
public:
    explicit CameraRawPixels(const KoColorSpace *cs) : m_cs(cs), m_layout(layoutOf(cs))
    {
        const KoColorProfile *profile = cs->profile();
        m_linear = (m_layout == RgbF16 || m_layout == RgbF32) && profile && profile->isLinear();
    }

    void read(const QVector<quint8> &raw, int n, ps::cr::Buffer &buf)
    {
        buf.r.resize(n); buf.g.resize(n); buf.b.resize(n); buf.a.resize(n);
        const quint8 *src = raw.constData();
        if (m_layout == Other) {
            m_tmp.resize(n * 8);
            m_cs->toRgbA16(src, m_tmp.data(), n);
            src = m_tmp.constData();
        }
        for (int i = 0; i < n; i++) {
            float r, g, b, a;
            fetch(src, i, r, g, b, a);
            buf.r[i] = m_linear ? r : ps::cr::srgbDecode(r);
            buf.g[i] = m_linear ? g : ps::cr::srgbDecode(g);
            buf.b[i] = m_linear ? b : ps::cr::srgbDecode(b);
            buf.a[i] = a;
        }
    }

    /// Writes the inner rect (offset ox, oy in the buffer) into raw.
    void write(const ps::cr::Buffer &buf, int ox, int oy, int w, int h, QVector<quint8> &raw)
    {
        const int n = w * h;
        const bool other = m_layout == Other;
        const int pixelSize = other ? 8 : m_cs->pixelSize();
        QVector<quint8> out(n * pixelSize);
        for (int y = 0; y < h; y++) {
            for (int x = 0; x < w; x++) {
                const size_t i = size_t(oy + y) * buf.width + (ox + x);
                float r = buf.r[i], g = buf.g[i], b = buf.b[i];
                if (!m_linear) {
                    r = ps::cr::srgbEncode(std::max(0.0f, r));
                    g = ps::cr::srgbEncode(std::max(0.0f, g));
                    b = ps::cr::srgbEncode(std::max(0.0f, b));
                }
                store(out.data(), y * w + x, r, g, b, buf.a[i]);
            }
        }
        if (other) {
            raw.resize(n * m_cs->pixelSize());
            m_cs->fromRgbA16(out.constData(), raw.data(), n);
        } else {
            raw = out;
        }
    }

private:
    void fetch(const quint8 *p, int i, float &r, float &g, float &b, float &a) const
    {
        switch (m_layout) {
        case BgrU8: {
            const quint8 *q = p + i * 4;
            b = q[0] / 255.0f; g = q[1] / 255.0f; r = q[2] / 255.0f; a = q[3] / 255.0f;
            return;
        }
        case RgbF16: {
            const quint16 *q = reinterpret_cast<const quint16 *>(p) + i * 4;
            r = ps::halfToFloat(q[0]); g = ps::halfToFloat(q[1]); b = ps::halfToFloat(q[2]);
            a = ps::halfToFloat(q[3]);
            return;
        }
        case RgbF32: {
            const float *q = reinterpret_cast<const float *>(p) + i * 4;
            r = q[0]; g = q[1]; b = q[2]; a = q[3];
            return;
        }
        default: {                              // BgrU16 and the RGBA16 conversion
            const quint16 *q = reinterpret_cast<const quint16 *>(p) + i * 4;
            b = q[0] / 65535.0f; g = q[1] / 65535.0f; r = q[2] / 65535.0f; a = q[3] / 65535.0f;
            return;
        }
        }
    }

    void store(quint8 *p, int i, float r, float g, float b, float a) const
    {
        auto u8 = [](float v) { return quint8(qBound(0.0f, v, 1.0f) * 255.0f + 0.5f); };
        auto u16 = [](float v) { return quint16(qBound(0.0f, v, 1.0f) * 65535.0f + 0.5f); };
        switch (m_layout) {
        case BgrU8: {
            quint8 *q = p + i * 4;
            q[0] = u8(b); q[1] = u8(g); q[2] = u8(r); q[3] = u8(a);
            return;
        }
        case RgbF16: {
            quint16 *q = reinterpret_cast<quint16 *>(p) + i * 4;
            q[0] = ps::floatToHalf(r); q[1] = ps::floatToHalf(g); q[2] = ps::floatToHalf(b);
            q[3] = ps::floatToHalf(a);
            return;
        }
        case RgbF32: {
            float *q = reinterpret_cast<float *>(p) + i * 4;
            q[0] = r; q[1] = g; q[2] = b; q[3] = a;
            return;
        }
        default: {
            quint16 *q = reinterpret_cast<quint16 *>(p) + i * 4;
            q[0] = u16(b); q[1] = u16(g); q[2] = u16(r); q[3] = u16(a);
            return;
        }
        }
    }

    const KoColorSpace *m_cs;
    Layout m_layout;
    bool m_linear = false;
    QVector<quint8> m_tmp;
};

// ------------------------------------------------------------- GPU
/// Where Camera Raw runs: KRITA_PS_CAMERARAW_GPU (environment) or the
/// psCameraRawGpu setting (kritarc, the ps_tools plugin's settings):
/// "auto" (default) - the GPU when there is a hardware one, "off" - always
/// the CPU, "warp" - Windows' software renderer (tests on machines without a
/// GPU; slower than the CPU code).
///
/// The setting is read on the GUI thread (now and every 0.4 s): Krita's
/// threads would get their own copy of kritarc (KSharedConfig is per
/// thread), without what a script has just changed.
QAtomicPointer<const QString> &cameraRawGpuSetting()
{
    static QAtomicPointer<const QString> setting(new QString(QStringLiteral("auto")));
    return setting;
}

void readCameraRawGpuSetting()
{
    const QString value = KisConfig(true).readEntry<QString>("psCameraRawGpu", QStringLiteral("auto")).trimmed().toLower();
    const QString *old = cameraRawGpuSetting().loadAcquire();
    if (old && *old == value) return;
    // the old string is kept (a few bytes per change): a render thread may
    // still be reading it
    cameraRawGpuSetting().storeRelease(new QString(value));
}

void watchCameraRawGpuSetting()
{
    static QTimer *timer = nullptr;
    if (timer || !QCoreApplication::instance()) return;
    readCameraRawGpuSetting();
    timer = new QTimer(QCoreApplication::instance());
    timer->setInterval(400);
    QObject::connect(timer, &QTimer::timeout, [] () { readCameraRawGpuSetting(); });
    timer->start();
}

QString cameraRawGpuMode()
{
    const QByteArray env = qgetenv("KRITA_PS_CAMERARAW_GPU");
    if (!env.isEmpty()) return QString::fromLatin1(env).trimmed().toLower();
    const QString *setting = cameraRawGpuSetting().loadAcquire();
    return setting ? *setting : QStringLiteral("auto");
}

/// Tells the ps_tools plugin where Camera Raw ran:
/// QApplication.instance().property("ps_cameraraw_gpu") is the GPU's name,
/// or "cpu: <why>". Set on the GUI thread, only when it changes.
void publishCameraRawStatus(const QString &status)
{
    static QMutex mutex;
    static QString last;
    {
        QMutexLocker l(&mutex);
        if (status == last) return;
        last = status;
    }
    QCoreApplication *app = QCoreApplication::instance();
    if (!app) return;
    QPointer<QCoreApplication> guard(app);
    QMetaObject::invokeMethod(app, [guard, status]() {
        if (guard) guard->setProperty("ps_cameraraw_gpu", status);
    }, Qt::QueuedConnection);
}

/// KRITA_PS_CAMERARAW_GPU_LOG=file: a line per Camera Raw tile (tests).
void logCameraRaw(const QString &line)
{
    const QByteArray path = qgetenv("KRITA_PS_CAMERARAW_GPU_LOG");
    if (path.isEmpty()) return;
    static QMutex mutex;
    QMutexLocker l(&mutex);
    QFile f(QString::fromLocal8Bit(path));
    if (f.open(QIODevice::Append | QIODevice::Text)) f.write((line + QLatin1Char('\n')).toUtf8());
}

#ifdef Q_OS_WIN
struct CameraRawGpu {
    std::mutex mutex;
    ps::cr::gpu::D3D11Backend *backend = nullptr;
    bool tried = false;
    bool warp = false;
    QString why;
};

CameraRawGpu &cameraRawGpu()
{
    static CameraRawGpu g;   // the device lives as long as Krita
    return g;
}
#endif

/// Camera Raw on the GPU. false: the CPU has to do it (no GPU, turned off,
/// or the GPU failed - buf is then unchanged).
bool cameraRawOnGpu(const ps::cr::Settings &s, ps::cr::Buffer &buf, const ps::cr::Frame &frame,
                    const ps::cr::ToneLuts &tone, const ps::cr::Target &target)
{
    const QString mode = cameraRawGpuMode();
    if (mode == QLatin1String("off") || mode == QLatin1String("0") || mode == QLatin1String("false") ||
        mode == QLatin1String("cpu")) {
        publishCameraRawStatus(QStringLiteral("cpu: off"));
        return false;
    }
#ifdef Q_OS_WIN
    const bool warp = mode == QLatin1String("warp");
    CameraRawGpu &g = cameraRawGpu();
    // one tile at a time on the GPU: Krita's threads take turns (the GPU
    // does a tile in a few milliseconds, they read and convert the next ones
    // meanwhile)
    std::lock_guard<std::mutex> lock(g.mutex);
    if (!g.tried || g.warp != warp) {
        delete g.backend;
        std::string info;
        g.backend = ps::cr::gpu::D3D11Backend::create(warp, &info);
        g.tried = true;
        g.warp = warp;
        g.why = QString::fromStdString(info);
        logCameraRaw(QStringLiteral("device: %1%2").arg(g.backend ? QString() : QStringLiteral("none, "), g.why));
    }
    if (!g.backend || g.backend->broken()) {
        publishCameraRawStatus(QStringLiteral("cpu: ") + (g.backend ? QStringLiteral("GPU error") : g.why));
        return false;
    }
    QElapsedTimer timer;
    timer.start();
    const int w = buf.width, h = buf.height;
    ps::cr::gpu::Pipeline pipeline(*g.backend);
    const bool ok = pipeline.run(s, buf, frame, tone, target);
    if (!ok) {
        const QString error = QString::fromStdString(g.backend->lastError());
        logCameraRaw(QStringLiteral("gpu failed: %1").arg(error));
        publishCameraRawStatus(QStringLiteral("cpu: GPU error ") + error);
        return false;
    }
    logCameraRaw(QStringLiteral("gpu %1x%2 lod %3 %4 ms").arg(w).arg(h).arg(frame.lod).arg(timer.nsecsElapsed() / 1e6, 0, 'f', 2));
    publishCameraRawStatus(QString::fromStdString(g.backend->adapter()));
    return true;
#else
    Q_UNUSED(s); Q_UNUSED(buf); Q_UNUSED(frame); Q_UNUSED(tone); Q_UNUSED(target);
    publishCameraRawStatus(QStringLiteral("cpu: no Direct3D 11"));
    return false;
#endif
}

int lodOf(KisPaintDeviceSP device)
{
    return device && device->defaultBounds() ? device->defaultBounds()->currentLevelOfDetail() : 0;
}

} // namespace

KisFilterPsCameraRaw::KisFilterPsCameraRaw()
    : KisFilter(id(), FiltersCategoryAdjustId, i18n("Camera Raw Filter (PS)"))
{
    setColorSpaceIndependence(FULLY_INDEPENDENT);
    setSupportsPainting(false);
    setSupportsAdjustmentLayers(true);
    setSupportsThreading(true);
    setShowConfigurationWidget(false);
    setSupportsLevelOfDetail(true);
}

QRect KisFilterPsCameraRaw::neededRect(const QRect &rect, const KisFilterConfigurationSP config, int lod) const
{
    const int b = ps::cr::border(cameraRawSettings(config), lod);
    return rect.adjusted(-b, -b, b, b);
}

QRect KisFilterPsCameraRaw::changedRect(const QRect &rect, const KisFilterConfigurationSP config, int lod) const
{
    const int b = ps::cr::border(cameraRawSettings(config), lod);
    return rect.adjusted(-b, -b, b, b);
}

void KisFilterPsCameraRaw::processImpl(KisPaintDeviceSP device, const QRect &applyRect,
                                       const KisFilterConfigurationSP config, KoUpdater *progressUpdater) const
{
    if (!device || applyRect.isEmpty()) return;
    const ps::cr::Settings s = cameraRawSettings(config);
    if (s.isIdentity()) {
        if (progressUpdater) progressUpdater->setProgress(100);
        return;
    }
    const int lod = lodOf(device);
    const int b = ps::cr::border(s, lod);
    const QRect area = applyRect.adjusted(-b, -b, b, b);

    const KoColorSpace *cs = device->colorSpace();
    QVector<quint8> raw(area.width() * area.height() * cs->pixelSize());
    device->readBytes(raw.data(), area);

    ps::cr::Buffer buf;
    buf.width = area.width();
    buf.height = area.height();
    buf.x0 = area.x();
    buf.y0 = area.y();
    CameraRawPixels pixels(cs);
    pixels.read(raw, buf.width * buf.height, buf);

    ps::cr::Frame frame;
    QRect bounds = device->defaultBounds() ? device->defaultBounds()->bounds() : QRect();
    if (bounds.isEmpty() || bounds.width() > 1000000) bounds = device->exactBounds();
    if (bounds.isEmpty()) bounds = applyRect;
    frame.x = bounds.x();
    frame.y = bounds.y();
    frame.width = bounds.width();
    frame.height = bounds.height();
    frame.lod = lod;

    ps::cr::ToneLuts tone;
    tone.build(s);
    if (progressUpdater) progressUpdater->setProgress(10);
    // only applyRect comes back: each step computes just what the later
    // steps still need (much less than area for the first, local ones)
    ps::cr::Target target;
    target.x = applyRect.x();
    target.y = applyRect.y();
    target.width = applyRect.width();
    target.height = applyRect.height();
    if (!cameraRawOnGpu(s, buf, frame, tone, target)) {
        QElapsedTimer timer;
        timer.start();
        ps::cr::process(s, buf, frame, tone, target);
        logCameraRaw(QStringLiteral("cpu %1x%2 lod %3 %4 ms").arg(area.width()).arg(area.height()).arg(lod).arg(timer.nsecsElapsed() / 1e6, 0, 'f', 2));
    }
    if (progressUpdater) progressUpdater->setProgress(90);

    QVector<quint8> out;
    pixels.write(buf, applyRect.x() - buf.x0, applyRect.y() - buf.y0, applyRect.width(),
                 applyRect.height(), out);
    device->writeBytes(out.constData(), applyRect);
    if (progressUpdater) progressUpdater->setProgress(100);
}

#include "ps_filters.moc"
