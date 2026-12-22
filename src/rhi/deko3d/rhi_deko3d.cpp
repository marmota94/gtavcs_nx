// Switch RHI backed by the pinned deko3d API. All recording and submission stays on the owner thread.
#include "rhi/rhi.h"
#include "switch/output.h"

#include <deko3d.h>
#include <algorithm>
#include <array>
#include <bit>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <map>
#include <stdexcept>
#include <vector>

namespace rhi
{
namespace
{
    uint32_t alignUp(uint32_t n, uint32_t alignment) { return (n + alignment - 1) & ~(alignment - 1); }

    struct Block
    {
        DkMemBlock handle = nullptr;
        void *cpu = nullptr;
        DkGpuAddr gpu = 0;
        std::map<uint32_t, uint32_t> free;
        ~Block() { if (handle) dkMemBlockDestroy(handle); }
    };

    struct Span
    {
        Block *block = nullptr;
        uint32_t offset = 0, size = 0;
        DkGpuAddr gpu() const { return block->gpu + offset; }
        unsigned char *cpu() const { return static_cast<unsigned char *>(block->cpu) + offset; }
    };

    // GPU image, upload and buffer allocations come from reusable blocks. Individual spans return after a frame fence.
    struct Arena
    {
        uint32_t blockSize, flags;
        std::vector<std::unique_ptr<Block>> blocks;

        Span take(DkDevice device, uint32_t size, uint32_t alignment)
        {
            if (!size || size > (1u << 30))
                throw std::runtime_error("deko3d: invalid allocation size");
            for (const auto &block : blocks)
            {
                for (auto it = block->free.begin(); it != block->free.end(); ++it)
                {
                    const uint32_t begin = it->first, end = begin + it->second;
                    const uint32_t offset = alignUp(begin, alignment);
                    if (offset > end || size > end - offset)
                        continue;
                    block->free.erase(it);
                    if (begin != offset)
                        block->free.emplace(begin, offset - begin);
                    if (offset + size != end)
                        block->free.emplace(offset + size, end - offset - size);
                    return {block.get(), offset, size};
                }
            }
            const uint32_t capacity = alignUp(std::max(blockSize, size), DK_MEMBLOCK_ALIGNMENT);
            auto block = std::make_unique<Block>();
            DkMemBlockMaker maker;
            dkMemBlockMakerDefaults(&maker, device, capacity);
            maker.flags = flags;
            block->handle = dkMemBlockCreate(&maker);
            if (!block->handle)
                throw std::runtime_error("deko3d: could not allocate a GPU memory block");
            if (flags & DkMemBlockFlags_CpuAccessMask)
                block->cpu = dkMemBlockGetCpuAddr(block->handle);
            block->gpu = dkMemBlockGetGpuAddr(block->handle);
            if (capacity != size)
                block->free.emplace(size, capacity - size);
            Span span{block.get(), 0, size};
            blocks.push_back(std::move(block));
            return span;
        }

        static void give(Span span)
        {
            if (!span.block)
                return;
            auto &ranges = span.block->free;
            auto next = ranges.lower_bound(span.offset);
            if (next != ranges.begin())
            {
                auto previous = std::prev(next);
                if (previous->first + previous->second == span.offset)
                {
                    span.offset = previous->first;
                    span.size += previous->second;
                    ranges.erase(previous);
                }
            }
            if (next != ranges.end() && span.offset + span.size == next->first)
            {
                span.size += next->second;
                next = ranges.erase(next);
            }
            ranges.emplace_hint(next, span.offset, span.size);
        }
    };

    constexpr uint32_t imageCount = 32768, samplerCount = 1024, noSlot = UINT32_MAX;

    struct Retired { Span span; uint32_t image = noSlot, sampler = noSlot; };

    struct Store
    {
        DkDevice device = nullptr;
        Arena images{32u << 20, DkMemBlockFlags_GpuCached | DkMemBlockFlags_Image, {}};
        Arena data{8u << 20, DkMemBlockFlags_CpuUncached | DkMemBlockFlags_GpuCached, {}};
        Arena code{2u << 20, DkMemBlockFlags_CpuUncached | DkMemBlockFlags_GpuCached | DkMemBlockFlags_Code, {}};
        std::vector<uint32_t> imageSlots, samplerSlots;
        std::vector<Retired> pending;
        bool descriptorsDirty = false;

        ~Store()
        {
            code.blocks.clear();
            data.blocks.clear();
            images.blocks.clear();
            if (device)
                dkDeviceDestroy(device);
        }

        void collect(const std::vector<Retired> &retired)
        {
            for (const auto &r : retired)
            {
                Arena::give(r.span);
                if (r.image != noSlot) imageSlots.push_back(r.image);
                if (r.sampler != noSlot) samplerSlots.push_back(r.sampler);
            }
        }

        static uint32_t slot(std::vector<uint32_t> &available)
        {
            if (available.empty())
                throw std::runtime_error("deko3d: GPU descriptor table exhausted");
            const uint32_t index = available.back();
            available.pop_back();
            return index;
        }
    };

    struct Image final : Texture
    {
        std::shared_ptr<Store> store;
        Span memory;
        DkImage image{};
        uint32_t slot = noSlot;
        explicit Image(const TextureDesc &desc, std::shared_ptr<Store> store_) : store(std::move(store_)) { m_desc = desc; }
        ~Image() override { if (memory.block) store->pending.push_back({memory, slot}); }
        DkImageView view() const
        {
            DkImageView result;
            dkImageViewDefaults(&result, &image);
            return result;
        }
    };

    struct BufferData
    {
        std::shared_ptr<Store> store;
        Span memory;
        BufferDesc desc;
        std::vector<unsigned char> shadow;
        uint32_t written = 0;
        uint64_t epoch = UINT64_MAX;
        BufferData(std::shared_ptr<Store> store_, const BufferDesc &desc_) : store(std::move(store_)), desc(desc_) {}
        ~BufferData() { if (memory.block && !desc.dynamic) store->pending.push_back({memory}); }
    };

    struct GpuBuffer final : Buffer
    {
        std::shared_ptr<BufferData> data;
        GpuBuffer(const BufferDesc &desc, const std::shared_ptr<Store> &store)
            : data(std::make_shared<BufferData>(store, desc)) { m_desc = desc; }
    };

    struct GpuSampler final : Sampler
    {
        std::shared_ptr<Store> store;
        uint32_t slot;
        GpuSampler(std::shared_ptr<Store> store_, uint32_t slot_) : store(std::move(store_)), slot(slot_) {}
        ~GpuSampler() override { store->pending.push_back({{}, noSlot, slot}); }
    };

    struct GraphicsState
    {
        static constexpr uint32_t blendWords = 7;
        const DkShader *shaders[2]{};
        DkRasterizerState raster{};
        DkColorState color{};
        DkColorWriteState mask{};
        // The command writer requires a spare word even when capturing a fixed-size command.
        std::array<uint32_t, blendWords + 1> blend{};
        DkDepthStencilState depth{};
        DkVtxBufferState vertex{};
        std::vector<DkVtxAttribState> attributes;
        DkPrimitive primitive{};
        bool blendEnabled = false;
    };

    struct GpuPipeline final : Pipeline { std::shared_ptr<GraphicsState> graphics = std::make_shared<GraphicsState>(); };

    DkImageFormat imageFormat(Format format)
    {
        switch (format)
        {
        case Format::RGBA8: return DkImageFormat_RGBA8_Unorm;
        case Format::R32F: return DkImageFormat_R32_Float;
        case Format::D32F: return DkImageFormat_ZF32;
        default: throw std::runtime_error("deko3d: unsupported image format");
        }
    }

    DkMsMode sampleMode(uint32_t samples)
    {
        switch (samples)
        {
        case 1: return DkMsMode_1x;
        case 2: return DkMsMode_2x;
        case 4: return DkMsMode_4x;
        case 8: return DkMsMode_8x;
        default: throw std::runtime_error("deko3d: unsupported sample count");
        }
    }

    constexpr DkBlendFactor blendFactors[]{
        DkBlendFactor_Zero, DkBlendFactor_One, DkBlendFactor_SrcAlpha, DkBlendFactor_InvSrcAlpha,
        DkBlendFactor_DstAlpha, DkBlendFactor_InvDstAlpha, DkBlendFactor_Src1Alpha, DkBlendFactor_InvSrc1Alpha,
        DkBlendFactor_ConstColor, DkBlendFactor_InvConstColor
    };
    constexpr DkBlendOp blendOps[]{DkBlendOp_Add, DkBlendOp_Sub, DkBlendOp_RevSub, DkBlendOp_Min, DkBlendOp_Max};
    constexpr DkPrimitive primitives[]{DkPrimitive_Triangles, DkPrimitive_TriangleStrip, DkPrimitive_Lines, DkPrimitive_Points};
    constexpr DkVtxAttribSize attributeSizes[]{
        DkVtxAttribSize_1x32, DkVtxAttribSize_2x32, DkVtxAttribSize_3x32, DkVtxAttribSize_4x32,
        DkVtxAttribSize_4x8, DkVtxAttribSize_1x32
    };

    struct Frame
    {
        DkCmdBuf commands = nullptr;
        DkFence fence{};
        Span commandBase;
        Span timing;
        uint64_t number = 0;
        bool inFlight = false;
        Span uploadPage;
        uint32_t uploadHead = 0;
        std::vector<Span> scratch;
        std::vector<Retired> retired;
    };

    class DekoDevice final : public Device
    {
    public:
        ~DekoDevice() override
        {
            if (m_queue)
            {
                dkQueueWaitIdle(m_queue);
                for (auto &frame : m_frames)
                    if (frame.inFlight)
                        readTiming(frame);
            }
            if (m_gpuLog) std::fclose(m_gpuLog);
            if (m_swap) dkSwapchainDestroy(m_swap);
            for (auto &frame : m_frames)
                if (frame.commands) dkCmdBufDestroy(frame.commands);
            if (m_blendCapture) dkCmdBufDestroy(m_blendCapture);
            if (m_queue) dkQueueDestroy(m_queue);
        }

        void init(const DeviceDesc &desc)
        {
            DkDeviceMaker deviceMaker;
            dkDeviceMakerDefaults(&deviceMaker);
            m_store->device = dkDeviceCreate(&deviceMaker);
            if (!m_store->device)
                throw std::runtime_error("deko3d: could not create device");
            DkQueueMaker queueMaker;
            dkQueueMakerDefaults(&queueMaker, m_store->device);
            queueMaker.flags &= ~DkQueueFlags_Compute;
            m_queue = dkQueueCreate(&queueMaker);
            if (!m_queue)
                throw std::runtime_error("deko3d: could not create graphics queue");
            DkCmdBufMaker captureMaker;
            dkCmdBufMakerDefaults(&captureMaker, m_store->device);
            m_blendCapture = dkCmdBufCreate(&captureMaker);
            if (!m_blendCapture)
                throw std::runtime_error("deko3d: could not create blend command buffer");

            for (uint32_t i = imageCount; i > 0; --i) m_store->imageSlots.push_back(i - 1);
            for (uint32_t i = samplerCount; i > 0; --i) m_store->samplerSlots.push_back(i - 1);
            m_images = m_store->data.take(m_store->device, sizeof(DkImageDescriptor) * imageCount, DK_IMAGE_DESCRIPTOR_ALIGNMENT);
            m_samplers = m_store->data.take(m_store->device, sizeof(DkSamplerDescriptor) * samplerCount, DK_SAMPLER_DESCRIPTOR_ALIGNMENT);

            m_width = std::max(1u, desc.width);
            m_height = std::max(1u, desc.height);
            if (desc.offscreen)
                resize(m_width, m_height);
            else
            {
                if (!desc.nativeWindow || m_width > GTAVCS_SURFACE_WIDTH || m_height > GTAVCS_SURFACE_HEIGHT)
                    throw std::runtime_error("deko3d: invalid output window");
                std::array<const DkImage *, 3> images{};
                for (size_t i = 0; i < images.size(); ++i)
                {
                    m_back[i] = makeImage({GTAVCS_SURFACE_WIDTH, GTAVCS_SURFACE_HEIGHT, Format::RGBA8, UsageRenderTarget, "deko3d display"}, true);
                    images[i] = &m_back[i]->image;
                }
                DkSwapchainMaker maker;
                dkSwapchainMakerDefaults(&maker, m_store->device, desc.nativeWindow, images.data(), images.size());
                m_swap = dkSwapchainCreate(&maker);
                if (!m_swap)
                    throw std::runtime_error("deko3d: could not create swapchain");
                resize(m_width, m_height);
            }

            if (const char *file = std::getenv("PS2X_GL_GPU_LOG"); file && *file)
                m_gpuLog = std::fopen(file, "w");
            if (m_gpuLog) std::fputs("frame,gpu_ms\n", m_gpuLog);
            for (auto &frame : m_frames)
            {
                DkCmdBufMaker maker;
                dkCmdBufMakerDefaults(&maker, m_store->device);
                maker.userData = this;
                maker.cbAddMem = [](void *user, DkCmdBuf cmd, size_t minimum) {
                    try
                    {
                        auto &device = *static_cast<DekoDevice *>(user);
                        const Span memory = device.scratch(static_cast<uint32_t>(std::max<size_t>(minimum, 256u << 10)), DK_CMDMEM_ALIGNMENT);
                        dkCmdBufAddMemory(cmd, memory.block->handle, memory.offset, memory.size);
                    }
                    catch (...)
                    {
                        std::fputs("[deko3d] could not extend command memory\n", stderr);
                        std::abort();
                    }
                };
                frame.commands = dkCmdBufCreate(&maker);
                if (!frame.commands)
                    throw std::runtime_error("deko3d: could not create command buffer");
                frame.commandBase = m_store->data.take(m_store->device, 256u << 10, DK_CMDMEM_ALIGNMENT);
                dkCmdBufAddMemory(frame.commands, frame.commandBase.block->handle, frame.commandBase.offset, frame.commandBase.size);
                if (m_gpuLog)
                    frame.timing = m_store->data.take(m_store->device, 32, 16);
            }
            m_defaultSampler = createSampler({});
            const uint32_t zero = 0;
            m_nullTexture = createTexture({1, 1, Format::RGBA8, UsageSampled, "deko3d null"}, &zero, 4);
            m_boundTextures.fill(UINT32_MAX);
            for (uint32_t slot = 0; slot < m_boundTextures.size(); ++slot)
                setTexture(slot, nullptr, nullptr);
        }

        Backend backend() const override { return Backend::Deko3D; }
        const std::string &adapterName() const override { static const std::string name = "Switch deko3d"; return name; }

        std::unique_ptr<Texture> createTexture(const TextureDesc &desc, const void *data, uint32_t pitch) override
        {
            auto image = makeImage(desc);
            if (data)
            {
                upload(*image, 0, 0, 0, image->desc().width, image->desc().height, data, pitch);
                if (image->desc().mipLevels > 1)
                    generateMips(*image);
            }
            return image;
        }

        std::unique_ptr<Texture> createTextureLevels(const TextureDesc &desc, const void *const *levels, uint32_t count) override
        {
            if (!levels || !count || count > static_cast<uint32_t>(std::bit_width(std::max(desc.width, desc.height))))
                throw std::runtime_error("deko3d: invalid mip chain");
            TextureDesc sized = desc;
            sized.mipLevels = count;
            sized.format = Format::RGBA8;
            sized.usage = UsageSampled;
            auto image = makeImage(sized);
            for (uint32_t i = 0; i < count; ++i)
                upload(*image, i, 0, 0, std::max(1u, sized.width >> i), std::max(1u, sized.height >> i), levels[i], 0);
            return image;
        }

        void updateTexture(Texture &texture, uint32_t x, uint32_t y, uint32_t w, uint32_t h, const void *data, uint32_t pitch) override
        {
            transferBarrier();
            upload(static_cast<Image &>(texture), 0, x, y, w, h, data, pitch);
        }

        bool readTexture(Texture &texture, uint32_t x, uint32_t y, uint32_t w, uint32_t h, void *out, uint32_t pitch) override
        {
            if (!out || texture.desc().samples > 1 || !inside(texture, x, y, w, h) || (pitch && pitch < w * 4))
                return false;
            const uint32_t row = alignUp(w * 4, DK_IMAGE_LINEAR_STRIDE_ALIGNMENT);
            const Span read = scratch(row * h, DK_IMAGE_LINEAR_STRIDE_ALIGNMENT);
            const DkCopyBuf buffer{read.gpu(), row, h};
            const DkImageRect rect{x, y, 0, w, h, 1};
            const auto view = static_cast<Image &>(texture).view();
            transferBarrier();
            dkCmdBufCopyImageToBuffer(commands(), &view, &rect, &buffer, 0);
            dkCmdBufBarrier(commands(), DkBarrier_Primitives, DkInvalidateFlags_L2Cache);
            submit();
            dkQueueWaitIdle(m_queue);
            if (dkQueueIsInErrorState(m_queue))
                throw std::runtime_error("deko3d: queue failed during readback");
            for (uint32_t i = 0; i < h; ++i)
                std::memcpy(static_cast<unsigned char *>(out) + i * size_t(pitch ? pitch : w * 4), read.cpu() + i * row, w * 4);
            return true;
        }

        void copyTexture(Texture &dst, uint32_t dx, uint32_t dy, Texture &src, uint32_t sx, uint32_t sy,
                         uint32_t w, uint32_t h) override
        {
            if (&src == &dst || src.desc().format != dst.desc().format || src.desc().samples != dst.desc().samples ||
                !inside(src, sx, sy, w, h) || !inside(dst, dx, dy, w, h))
                throw std::runtime_error("deko3d: incompatible image copy");
            const auto from = static_cast<Image &>(src).view(), to = static_cast<Image &>(dst).view();
            const DkImageRect srcRect{sx, sy, 0, w, h, 1}, dstRect{dx, dy, 0, w, h, 1};
            transferBarrier();
            dkCmdBufCopyImage(commands(), &from, &srcRect, &to, &dstRect, 0);
            m_transfer = true;
        }

        void resolveTexture(Texture &dst, Texture &src) override
        {
            if (src.desc().samples <= 1 || dst.desc().samples != 1 || src.desc().format != dst.desc().format ||
                src.desc().width != dst.desc().width || src.desc().height != dst.desc().height)
                throw std::runtime_error("deko3d: incompatible MSAA resolve");
            const auto from = static_cast<Image &>(src).view(), to = static_cast<Image &>(dst).view();
            transferBarrier();
            dkCmdBufResolveImage(commands(), &from, &to);
            m_transfer = true;
        }

        void generateMips(Texture &texture) override
        {
            const auto &desc = texture.desc();
            if (desc.mipLevels <= 1)
                return;
            auto from = static_cast<Image &>(texture).view();
            from.mipLevelCount = 1;
            auto to = from;
            for (uint32_t i = 1; i < desc.mipLevels; ++i)
            {
                from.mipLevelOffset = i - 1;
                to.mipLevelOffset = i;
                const DkImageRect src{0, 0, 0, std::max(1u, desc.width >> (i - 1)), std::max(1u, desc.height >> (i - 1)), 1};
                const DkImageRect dst{0, 0, 0, std::max(1u, desc.width >> i), std::max(1u, desc.height >> i), 1};
                transferBarrier();
                dkCmdBufBlitImage(commands(), &from, &src, &to, &dst, DkBlitFlag_FilterLinear, 0);
            }
            m_transfer = true;
        }

        std::unique_ptr<Buffer> createBuffer(const BufferDesc &desc, const void *data) override
        {
            if (!desc.size || desc.size > (1u << 30) || (desc.usage == BufferUsage::Constant && desc.size > DK_UNIFORM_BUF_MAX_SIZE))
                return nullptr;
            auto buffer = std::make_unique<GpuBuffer>(desc, m_store);
            write(*buffer, data, data ? desc.size : 0);
            return buffer;
        }

        void updateBuffer(Buffer &buffer, const void *data, size_t size) override
        {
            if (data && size)
                write(static_cast<GpuBuffer &>(buffer), data, std::min(size, buffer.desc().size));
        }

        std::unique_ptr<Sampler> createSampler(const SamplerDesc &desc) override
        {
            auto sampler = std::make_unique<GpuSampler>(m_store, Store::slot(m_store->samplerSlots));
            DkSampler state;
            dkSamplerDefaults(&state);
            const bool linear = desc.filter == Filter::Linear;
            state.minFilter = state.magFilter = linear ? DkFilter_Linear : DkFilter_Nearest;
            state.mipFilter = linear ? DkMipFilter_Linear : DkMipFilter_Nearest;
            state.wrapMode[0] = desc.wrapU == Wrap::Repeat ? DkWrapMode_Repeat : DkWrapMode_ClampToEdge;
            state.wrapMode[1] = desc.wrapV == Wrap::Repeat ? DkWrapMode_Repeat : DkWrapMode_ClampToEdge;
            state.maxAnisotropy = static_cast<float>(std::clamp(desc.anisotropy, 1u, 16u));
            DkSamplerDescriptor descriptor;
            dkSamplerDescriptorInitialize(&descriptor, &state);
            std::memcpy(m_samplers.cpu() + sampler->slot * sizeof(descriptor), &descriptor, sizeof(descriptor));
            m_store->descriptorsDirty = true;
            return sampler;
        }

        std::unique_ptr<Pipeline> createPipeline(const PipelineDesc &desc) override
        {
            auto pipeline = std::make_unique<GpuPipeline>();
            auto &p = *pipeline->graphics;
            p.shaders[0] = shader(desc.vertex, DkStage_Vertex);
            p.shaders[1] = shader(desc.pixel, DkStage_Fragment);
            if (!p.shaders[0] || !p.shaders[1] || desc.attributes.size() > 16)
                return nullptr;
            dkRasterizerStateDefaults(&p.raster);
            p.raster.cullMode = DkFace_None;
            p.raster.provokingVertex = DkProvokingVertex_First;
            p.raster.depthClampEnable = !desc.depthClip;
            dkColorStateDefaults(&p.color);
            dkColorStateSetBlendEnable(&p.color, 0, desc.blend.enable);
            p.blendEnabled = desc.blend.enable;
            dkColorWriteStateDefaults(&p.mask);
            dkColorWriteStateSetMask(&p.mask, 0, desc.blend.writeMask);
            const auto &b = desc.blend;
            if (b.enable)
            {
                DkBlendState blend;
                dkBlendStateDefaults(&blend);
                dkBlendStateSetOps(&blend, blendOps[unsigned(b.colorOp)], blendOps[unsigned(b.alphaOp)]);
                dkBlendStateSetFactors(&blend, blendFactors[unsigned(b.srcColor)], blendFactors[unsigned(b.dstColor)],
                                       blendFactors[unsigned(b.srcAlpha)], blendFactors[unsigned(b.dstAlpha)]);
                dkCmdBufBeginCaptureCmds(m_blendCapture, p.blend.data(), p.blend.size());
                dkCmdBufBindBlendStates(m_blendCapture, 0, &blend, 1);
                if (dkCmdBufEndCaptureCmds(m_blendCapture) != GraphicsState::blendWords)
                    throw std::runtime_error("deko3d: unexpected blend command size");
                if (b.dstColor != b.dstAlpha)
                {
                    // deko3d 0.5.0 writes dstColorBlendFactor to FuncAlphaDst too. Capture the correct final word.
                    std::array<uint32_t, GraphicsState::blendWords + 1> alpha{};
                    blend.dstColorBlendFactor = blend.dstAlphaBlendFactor;
                    dkCmdBufBeginCaptureCmds(m_blendCapture, alpha.data(), alpha.size());
                    dkCmdBufBindBlendStates(m_blendCapture, 0, &blend, 1);
                    if (dkCmdBufEndCaptureCmds(m_blendCapture) != GraphicsState::blendWords || alpha[0] != p.blend[0] || alpha[3] != alpha[6])
                        throw std::runtime_error("deko3d: unexpected alpha blend command");
                    p.blend[6] = alpha[6];
                }
            }
            dkDepthStencilStateDefaults(&p.depth);
            p.depth.depthTestEnable = desc.depth.test || desc.depth.write;
            p.depth.depthWriteEnable = desc.depth.write;
            p.depth.depthCompareOp = desc.depth.test ? static_cast<DkCompareOp>(unsigned(desc.depth.func) + 1) : DkCompareOp_Always;
            p.vertex = {desc.stride, 0};
            p.primitive = primitives[unsigned(desc.topology)];
            for (const auto &attribute : desc.attributes)
            {
                if (attribute.offset >= (1u << 14))
                    return nullptr;
                DkVtxAttribState state{};
                state.offset = attribute.offset;
                state.size = attributeSizes[unsigned(attribute.format)];
                state.type = attribute.format == VertexFormat::UInt1 ? DkVtxAttribType_Uint :
                             attribute.format == VertexFormat::UByte4Norm ? DkVtxAttribType_Unorm : DkVtxAttribType_Float;
                p.attributes.push_back(state);
            }
            return pipeline;
        }

        void beginPass(const PassDesc &pass) override
        {
            m_color = pass.depthOnly ? nullptr : static_cast<Image *>(pass.color);
            m_depth = static_cast<Image *>(pass.depth);
            const bool window = !pass.depthOnly && !m_color;
            if (window)
            {
                if (m_swap && m_slot < 0)
                {
                    m_slot = dkQueueAcquireImage(m_queue, m_swap);
                    if (m_slot < 0 || static_cast<size_t>(m_slot) >= m_back.size())
                        throw std::runtime_error("deko3d: could not acquire a swapchain image");
                }
                m_color = m_back[m_swap ? m_slot : 0].get();
            }
            const Image *size = m_color ? m_color : m_depth;
            if (!size || (m_color && m_depth &&
                      (m_color->desc().width != m_depth->desc().width || m_color->desc().height != m_depth->desc().height ||
                       m_color->desc().samples != m_depth->desc().samples)))
                throw std::runtime_error("deko3d: incompatible render pass targets");
            consumeTransfers();
            const auto color = m_color ? m_color->view() : DkImageView{};
            const auto depth = m_depth ? m_depth->view() : DkImageView{};
            const auto *colorViews = &color;
            dkCmdBufBindRenderTargets(commands(), m_color ? &colorViews : nullptr, m_color ? 1 : 0, m_depth ? &depth : nullptr);
            DkMultisampleState ms;
            dkMultisampleStateDefaults(&ms);
            ms.mode = ms.rasterizerMode = sampleMode(size->desc().samples);
            if (size->desc().samples > 1)
                dkMultisampleStateSetLocations(&ms, nullptr, 0);
            dkCmdBufBindMultisampleState(commands(), &ms);
            const uint32_t w = window ? m_width : size->desc().width;
            const uint32_t h = window ? m_height : size->desc().height;
            setViewport(0, 0, w, h);
            setScissor(0, 0, w, h);
            if (pass.clearColor && m_color)
                dkCmdBufClearColor(commands(), 0, DkColorMask_RGBA, pass.clearRgba);
            if (pass.clearDepth && m_depth)
                dkCmdBufClearDepthStencil(commands(), true, pass.clearDepthValue, 0, 0);
            m_active = true;
        }

        void endPass() override
        {
            if (m_active)
                dkCmdBufBarrier(commands(), DkBarrier_Fragments, DkInvalidateFlags_Image);
            m_active = false;
            m_color = m_depth = nullptr;
        }

        void setViewport(float x, float y, float w, float h) override
        {
            if (m_viewport == std::array<float, 4>{x, y, w, h})
                return;
            m_viewport = {x, y, w, h};
            const DkViewport viewport{x, y, w, h, 0.0f, 1.0f};
            dkCmdBufSetViewports(commands(), 0, &viewport, 1);
        }

        void setScissor(int x, int y, int w, int h) override
        {
            DkScissor scissor{static_cast<uint32_t>(std::max(0, x)), static_cast<uint32_t>(std::max(0, y)),
                              static_cast<uint32_t>(std::max(0, w + std::min(0, x))),
                              static_cast<uint32_t>(std::max(0, h + std::min(0, y)))};
            const std::array<uint32_t, 4> rect{scissor.x, scissor.y, scissor.width, scissor.height};
            if (m_scissor == rect)
                return;
            m_scissor = rect;
            dkCmdBufSetScissors(commands(), 0, &scissor, 1);
        }

        void setBlendConstant(const float value[4]) override
        {
            dkCmdBufSetBlendConst(commands(), value[0], value[1], value[2], value[3]);
        }

        void setPipeline(Pipeline &pipeline) override
        {
            const auto &next = static_cast<GpuPipeline &>(pipeline).graphics;
            if (m_pipeline == next)
                return;
            const auto cmd = commands();
            auto previous = m_pipeline;
            m_pipeline = next;
            auto &p = *m_pipeline;
            if (!previous || !std::equal(std::begin(p.shaders), std::end(p.shaders), std::begin(previous->shaders)))
                dkCmdBufBindShaders(cmd, DkStageFlag_GraphicsMask, p.shaders, 2);
            if (!previous || p.raster.depthClampEnable != previous->raster.depthClampEnable)
                dkCmdBufBindRasterizerState(cmd, &p.raster);
            if (!previous || p.blendEnabled != previous->blendEnabled)
                dkCmdBufBindColorState(cmd, &p.color);
            if (!previous || p.mask.masks != previous->mask.masks)
                dkCmdBufBindColorWriteState(cmd, &p.mask);
            if (p.blendEnabled && (!previous || !previous->blendEnabled || p.blend != previous->blend))
                dkCmdBufReplayCmds(cmd, p.blend.data(), GraphicsState::blendWords);
            dkCmdBufBindDepthStencilState(cmd, &p.depth);
            dkCmdBufBindVtxAttribState(cmd, p.attributes.data(), p.attributes.size());
            dkCmdBufBindVtxBufferState(cmd, &p.vertex, p.attributes.empty() ? 0 : 1);
        }

        void setVertexBuffer(Buffer &buffer, uint32_t offset) override
        {
            if (buffer.desc().usage != BufferUsage::Vertex || offset > buffer.desc().size)
                throw std::runtime_error("deko3d: invalid vertex buffer");
            m_vertex = static_cast<GpuBuffer &>(buffer).data;
            m_vertexOffset = offset;
        }

        void setIndexBuffer(Buffer &buffer, bool indices32) override
        {
            if (buffer.desc().usage != BufferUsage::Index)
                throw std::runtime_error("deko3d: invalid index buffer");
            m_index = static_cast<GpuBuffer &>(buffer).data;
            m_indexFormat = indices32 ? DkIdxFormat_Uint32 : DkIdxFormat_Uint16;
        }

        void setTexture(uint32_t slot, Texture *texture, Sampler *sampler) override
        {
            if (slot >= m_boundTextures.size())
                throw std::runtime_error("deko3d: invalid texture binding");
            const auto &image = static_cast<Image &>(texture ? *texture : *m_nullTexture);
            if (image.slot == noSlot || image.desc().samples > 1 || (texture && (texture == m_color || texture == m_depth)))
                throw std::runtime_error("deko3d: invalid or aliased sampled image");
            const auto &state = static_cast<GpuSampler &>(sampler ? *sampler : *m_defaultSampler);
            const DkResHandle handle = dkMakeTextureHandle(image.slot, state.slot);
            if (m_boundTextures[slot] != handle)
            {
                dkCmdBufBindTextures(commands(), DkStage_Fragment, slot, &handle, 1);
                m_boundTextures[slot] = handle;
            }
        }

        void setConstants(uint32_t slot, Buffer &buffer) override
        {
            if (slot >= m_constants.size() || buffer.desc().usage != BufferUsage::Constant)
                throw std::runtime_error("deko3d: invalid constant buffer");
            m_constants[slot] = static_cast<GpuBuffer &>(buffer).data;
        }

        void draw(uint32_t count, uint32_t first) override
        {
            if (!count)
                return;
            prepareDraw(uint64_t(first) + count);
            dkCmdBufDraw(commands(), m_pipeline->primitive, count, 1, first, 0);
        }

        void drawIndexed(uint32_t count, uint32_t first, int32_t base) override
        {
            if (!count)
                return;
            if (m_index) materialize(*m_index);
            if (!m_index || (uint64_t(first) + count) * (m_indexFormat == DkIdxFormat_Uint32 ? 4 : 2) > m_index->memory.size)
                throw std::runtime_error("deko3d: indexed draw outside its buffer");
            prepareDraw(0);
            if (m_boundIndex != m_index->memory.gpu() || m_boundIndexFormat != m_indexFormat)
            {
                dkCmdBufBindIdxBuffer(commands(), m_indexFormat, m_index->memory.gpu());
                m_boundIndex = m_index->memory.gpu();
                m_boundIndexFormat = m_indexFormat;
            }
            dkCmdBufDrawIndexed(commands(), m_pipeline->primitive, count, 1, first, base, 0);
        }

        void pushMarker(const char *) override {}
        void popMarker() override {}
        void backbufferSize(uint32_t &w, uint32_t &h) const override { w = m_width; h = m_height; }

        void resize(uint32_t w, uint32_t h) override
        {
            if (!w || !h)
                return;
            if (m_swap)
            {
                m_width = std::min<uint32_t>(w, GTAVCS_SURFACE_WIDTH);
                m_height = std::min<uint32_t>(h, GTAVCS_SURFACE_HEIGHT);
                dkSwapchainSetCrop(m_swap, 0, 0, m_width, m_height);
            }
            else if (!m_back[0] || m_width != w || m_height != h)
            {
                m_back[0] = makeImage({w, h, Format::RGBA8, UsageRenderTarget | UsageSampled, "deko3d offscreen"});
                m_width = w;
                m_height = h;
            }
        }

        void present(PresentMode mode) override
        {
            if (m_active)
                endPass();
            const auto cmd = commands();
            auto &frame = m_frames[m_frame];
            if (m_gpuLog)
                dkCmdBufReportCounter(cmd, DkCounter_Timestamp, frame.timing.gpu() + 16);
            submit();
            if (m_slot >= 0)
            {
                const int interval = mode == PresentMode::Vsync ? 1 : 0;
                if (m_interval != interval)
                {
                    dkSwapchainSetSwapInterval(m_swap, interval);
                    m_interval = interval;
                }
                dkQueuePresentImage(m_queue, m_swap, m_slot);
                m_slot = -1;
            }
            dkQueueSignalFence(m_queue, &frame.fence, true);
            dkQueueFlush(m_queue);
            frame.inFlight = true;
            frame.number = ++m_presented;
            frame.retired.swap(m_store->pending);
            m_frame = (m_frame + 1) % m_frames.size();
            m_open = false;
        }

        bool uiInit() override { return false; }
        void uiNewFrame() override {}
        void uiRender(void *) override {}
        void uiShutdown() override {}

    private:
        static bool inside(Texture &texture, uint32_t x, uint32_t y, uint32_t w, uint32_t h)
        {
            const auto &d = texture.desc();
            return w && h && uint64_t(x) + w <= d.width && uint64_t(y) + h <= d.height;
        }

        std::unique_ptr<Image> makeImage(TextureDesc desc, bool presentable = false)
        {
            desc.width = std::max(1u, desc.width);
            desc.height = std::max(1u, desc.height);
            desc.samples = std::max(1u, desc.samples);
            const uint32_t levels = std::bit_width(std::max(desc.width, desc.height));
            desc.mipLevels = desc.samples > 1 ? 1 : desc.mipLevels ? std::min(desc.mipLevels, levels) : levels;
            DkImageLayoutMaker maker;
            dkImageLayoutMakerDefaults(&maker, m_store->device);
            maker.type = desc.samples > 1 ? DkImageType_2DMS : DkImageType_2D;
            maker.dimensions[0] = desc.width;
            maker.dimensions[1] = desc.height;
            maker.mipLevels = desc.mipLevels;
            maker.format = imageFormat(desc.format);
            maker.msMode = sampleMode(desc.samples);
            if (desc.usage & (UsageRenderTarget | UsageDepth)) maker.flags |= DkImageFlags_UsageRender;
            if (presentable) maker.flags |= DkImageFlags_UsagePresent;
            if (desc.format != Format::D32F && (desc.samples > 1 || desc.mipLevels > 1 || (desc.usage & UsageRenderTarget)))
                maker.flags |= DkImageFlags_Usage2DEngine;
            DkImageLayout layout;
            dkImageLayoutInitialize(&layout, &maker);
            const auto bytes = dkImageLayoutGetSize(&layout);
            if (!bytes || bytes > (1u << 30))
                throw std::runtime_error("deko3d: unsupported image allocation");
            auto image = std::make_unique<Image>(desc, m_store);
            image->memory = m_store->images.take(m_store->device, static_cast<uint32_t>(bytes), dkImageLayoutGetAlignment(&layout));
            dkImageInitialize(&image->image, &layout, image->memory.block->handle, image->memory.offset);
            if (desc.usage & UsageSampled && desc.samples == 1)
            {
                image->slot = Store::slot(m_store->imageSlots);
                const auto view = image->view();
                DkImageDescriptor descriptor;
                dkImageDescriptorInitialize(&descriptor, &view, false, false);
                std::memcpy(m_images.cpu() + image->slot * sizeof(descriptor), &descriptor, sizeof(descriptor));
                m_store->descriptorsDirty = true;
            }
            return image;
        }

        void upload(Image &image, uint32_t mip, uint32_t x, uint32_t y, uint32_t w, uint32_t h, const void *data, uint32_t pitch)
        {
            if (!data || image.desc().samples > 1 || image.desc().format == Format::D32F ||
                uint64_t(x) + w > std::max(1u, image.desc().width >> mip) ||
                uint64_t(y) + h > std::max(1u, image.desc().height >> mip) || (pitch && pitch < w * 4))
                throw std::runtime_error("deko3d: invalid image upload");
            auto view = image.view();
            view.mipLevelOffset = mip;
            view.mipLevelCount = 1;
            const uint32_t row = alignUp(w * 4, DK_IMAGE_LINEAR_STRIDE_ALIGNMENT);
            const Span staging = uploadSpan(row * h, DK_IMAGE_LINEAR_STRIDE_ALIGNMENT);
            for (uint32_t i = 0; i < h; ++i)
                std::memcpy(staging.cpu() + i * row, static_cast<const unsigned char *>(data) + i * size_t(pitch ? pitch : w * 4), w * 4);
            const DkCopyBuf buffer{staging.gpu(), row, h};
            const DkImageRect rect{x, y, 0, w, h, 1};
            dkCmdBufCopyBufferToImage(commands(), &buffer, &view, &rect, 0);
            m_transfer = true;
        }

        void write(GpuBuffer &buffer, const void *bytes, size_t size)
        {
            auto &storage = *buffer.data;
            auto &memory = storage.memory;
            const bool uniform = buffer.desc().usage == BufferUsage::Constant;
            const uint32_t alignment = uniform ? DK_UNIFORM_BUF_ALIGNMENT : 16;
            const uint32_t capacity = uniform ? alignUp(buffer.desc().size, DK_UNIFORM_BUF_ALIGNMENT) : buffer.desc().size;
            if (storage.desc.dynamic)
            {
                if (storage.shadow.empty()) storage.shadow.resize(capacity);
                if (bytes) std::memcpy(storage.shadow.data(), bytes, size);
                if (uniform && size < capacity) std::memset(storage.shadow.data() + size, 0, capacity - size);
                storage.written = uniform || !size ? capacity : size;
                storage.epoch = UINT64_MAX;
                return;
            }
            const Span next = m_store->data.take(m_store->device, capacity, alignment);
            if (bytes)
                std::memcpy(next.cpu(), bytes, size);
            if (uniform && size < capacity)
                std::memset(next.cpu() + size, 0, capacity - size);
            if (memory.block)
                m_store->pending.push_back({memory});
            memory = next;
            m_bufferUpload = true;
        }

        void materialize(BufferData &buffer)
        {
            if (!buffer.desc.dynamic || buffer.epoch == m_presented)
                return;
            const uint32_t alignment = buffer.desc.usage == BufferUsage::Constant ? DK_UNIFORM_BUF_ALIGNMENT : 16;
            const Span span = uploadSpan(buffer.written, alignment);
            std::memcpy(span.cpu(), buffer.shadow.data(), buffer.written);
            buffer.memory = span;
            buffer.epoch = m_presented;
        }

        const DkShader *shader(const ShaderCode &code, DkStage stage)
        {
            if (!code.data || code.size < 24 || code.size > 512u * 1024 || std::memcmp(code.data, "DKSH", 4) != 0)
                return nullptr;
            if (auto found = m_shaders.find(code.data); found != m_shaders.end())
                return dkShaderGetStage(&found->second) == stage ? &found->second : nullptr;
            const Span storage = m_store->code.take(m_store->device, code.size, DK_SHADER_CODE_ALIGNMENT);
            std::memcpy(storage.cpu(), code.data, code.size);
            DkShaderMaker maker;
            dkShaderMakerDefaults(&maker, storage.block->handle, storage.offset);
            DkShader program;
            dkShaderInitialize(&program, &maker);
            if (!dkShaderIsValid(&program) || dkShaderGetStage(&program) != stage)
                return nullptr;
            return &m_shaders.emplace(code.data, program).first->second;
        }

        void prepareDraw(uint64_t end)
        {
            if (!m_active || !m_pipeline)
                throw std::runtime_error("deko3d: draw outside render pass or without pipeline");
            consumeTransfers();
            uint32_t invalidate = 0;
            if (m_store->descriptorsDirty) invalidate |= DkInvalidateFlags_Descriptors;
            if (m_bufferUpload) invalidate |= DkInvalidateFlags_Shader;
            if (invalidate)
            {
                dkCmdBufBarrier(commands(), DkBarrier_None, invalidate);
                m_store->descriptorsDirty = m_bufferUpload = false;
            }
            if (!m_pipeline->attributes.empty())
            {
                if (m_vertex) materialize(*m_vertex);
                if (!m_vertex || m_vertexOffset > m_vertex->memory.size ||
                    end * m_pipeline->vertex.stride > m_vertex->memory.size - m_vertexOffset)
                    throw std::runtime_error("deko3d: vertex draw outside its buffer");
                const DkBufExtents vertex{m_vertex->memory.gpu() + m_vertexOffset, m_vertex->memory.size - m_vertexOffset};
                if (vertex.addr != m_boundVertex.addr || vertex.size != m_boundVertex.size)
                {
                    dkCmdBufBindVtxBuffers(commands(), 0, &vertex, 1);
                    m_boundVertex = vertex;
                }
            }
            for (uint32_t slot = 0; slot < m_constants.size(); ++slot)
            {
                if (!m_constants[slot])
                    continue;
                materialize(*m_constants[slot]);
                const auto &memory = m_constants[slot]->memory;
                if (m_boundConstants[slot].addr == memory.gpu() && m_boundConstants[slot].size == memory.size)
                    continue;
                dkCmdBufBindUniformBuffer(commands(), DkStage_Vertex, slot, memory.gpu(), memory.size);
                dkCmdBufBindUniformBuffer(commands(), DkStage_Fragment, slot, memory.gpu(), memory.size);
                m_boundConstants[slot] = {memory.gpu(), memory.size};
            }
        }

        Span scratch(uint32_t size, uint32_t alignment)
        {
            const Span span = m_store->data.take(m_store->device, size, alignment);
            m_frames[m_frame].scratch.push_back(span);
            return span;
        }

        Span uploadSpan(uint32_t size, uint32_t alignment)
        {
            commands();
            auto &frame = m_frames[m_frame];
            constexpr uint32_t pageBytes = 1u << 20;
            if (size > pageBytes)
                return scratch(size, alignment);
            uint32_t offset = alignUp(frame.uploadHead, alignment);
            if (!frame.uploadPage.block || offset > pageBytes - size)
            {
                frame.uploadPage = scratch(pageBytes, DK_UNIFORM_BUF_ALIGNMENT);
                offset = 0;
            }
            frame.uploadHead = offset + size;
            return {frame.uploadPage.block, frame.uploadPage.offset + offset, size};
        }

        DkCmdBuf commands()
        {
            auto &frame = m_frames[m_frame];
            if (!m_open)
            {
                if (frame.inFlight)
                {
                    if (dkFenceWait(&frame.fence, 5000000000) != DkResult_Success || dkQueueIsInErrorState(m_queue))
                        throw std::runtime_error("deko3d: frame fence did not complete");
                    readTiming(frame);
                    dkCmdBufClear(frame.commands);
                    // Clear keeps the last command slice attached; switch back before freeing overflow pages.
                    dkCmdBufAddMemory(frame.commands, frame.commandBase.block->handle, frame.commandBase.offset, frame.commandBase.size);
                    for (Span memory : frame.scratch) Arena::give(memory);
                    frame.scratch.clear();
                    frame.uploadPage = {};
                    frame.uploadHead = 0;
                    m_store->collect(frame.retired);
                    frame.retired.clear();
                    frame.inFlight = false;
                }
                m_open = true;
                m_bufferUpload = true;
                if (!m_presented)
                {
                    dkCmdBufBindImageDescriptorSet(frame.commands, m_images.gpu(), imageCount);
                    dkCmdBufBindSamplerDescriptorSet(frame.commands, m_samplers.gpu(), samplerCount);
                }
                if (m_gpuLog)
                    dkCmdBufReportCounter(frame.commands, DkCounter_TimestampPipelineTop, frame.timing.gpu());
            }
            return frame.commands;
        }

        void submit()
        {
            if (!m_open)
                return;
            if (const DkCmdList list = dkCmdBufFinishList(m_frames[m_frame].commands))
                dkQueueSubmitCommands(m_queue, list);
        }

        void transferBarrier()
        {
            dkCmdBufBarrier(commands(), DkBarrier_Full, DkInvalidateFlags_Image);
            m_transfer = false;
        }

        void consumeTransfers() { if (m_transfer) transferBarrier(); }

        void readTiming(const Frame &frame)
        {
            if (!m_gpuLog)
                return;
            std::array<uint64_t, 4> report{};
            std::memcpy(report.data(), frame.timing.cpu(), sizeof(report));
            if (report[1] && report[3] >= report[1])
                std::fprintf(m_gpuLog, "%llu,%.6f\n", static_cast<unsigned long long>(frame.number),
                             dkTimestampToNs(report[3] - report[1]) / 1e6);
        }

        std::shared_ptr<Store> m_store = std::make_shared<Store>();
        DkQueue m_queue = nullptr;
        DkCmdBuf m_blendCapture = nullptr;
        DkSwapchain m_swap = nullptr;
        std::array<Frame, 3> m_frames{};
        std::array<std::unique_ptr<Image>, 3> m_back;
        std::map<const void *, DkShader> m_shaders;
        Span m_images, m_samplers;
        std::unique_ptr<Sampler> m_defaultSampler;
        std::unique_ptr<Texture> m_nullTexture;
        std::shared_ptr<GraphicsState> m_pipeline;
        std::array<std::shared_ptr<BufferData>, 8> m_constants;
        std::shared_ptr<BufferData> m_vertex, m_index;
        std::array<DkResHandle, 8> m_boundTextures{};
        std::array<DkBufExtents, 8> m_boundConstants{};
        DkBufExtents m_boundVertex{};
        DkGpuAddr m_boundIndex = 0;
        DkIdxFormat m_indexFormat = DkIdxFormat_Uint16, m_boundIndexFormat = DkIdxFormat_Uint16;
        Image *m_color = nullptr, *m_depth = nullptr;
        std::array<float, 4> m_viewport{};
        std::array<uint32_t, 4> m_scissor{UINT32_MAX, 0, 0, 0};
        uint32_t m_frame = 0, m_width = 0, m_height = 0, m_vertexOffset = 0;
        uint64_t m_presented = 0;
        int m_slot = -1, m_interval = -1;
        bool m_open = false, m_active = false, m_transfer = false, m_bufferUpload = false;
        FILE *m_gpuLog = nullptr;
    };
}

std::unique_ptr<Device> createDeko3DDevice(const DeviceDesc &desc, std::string &error)
{
    try
    {
        auto device = std::make_unique<DekoDevice>();
        device->init(desc);
        return device;
    }
    catch (const std::exception &e)
    {
        error = e.what();
        return nullptr;
    }
}
}
