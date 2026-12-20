#include "rhi_tests/rhi_conformance.h"

#include <switch.h>
#include <algorithm>
#include <cstdio>
#include <fstream>
#include <stdexcept>
#include <sys/stat.h>

int main()
{
    const bool sockets = R_SUCCEEDED(socketInitializeDefault());
    if (sockets) nxlinkStdio();
    const std::string prefix = "sdmc:/switch/gtavcs_nx";
    const std::string output = prefix + "/rhi-deko3d";
    mkdir(prefix.c_str(), 0777);
    mkdir(output.c_str(), 0777);
    std::ofstream summary(output + "/summary.txt");
    summary << "RUNNING\n" << std::flush;
    if (!summary)
        return 1;

    int failures = 1;
    try
    {
        rhi::DeviceDesc desc;
        desc.backend = rhi::Backend::Deko3D;
        desc.offscreen = true;
        desc.width = 640;
        desc.height = 448;
        std::string error;
        auto device = rhi::createDevice(desc, error);
        if (!device) throw std::runtime_error(error);
        std::ofstream index(output + "/index.tsv"), checks(output + "/checks.tsv"), log(output + "/scenes.txt");
        if (!index || !checks || !log) throw std::runtime_error("cannot write RHI evidence");
        int images = 0;
        conformance::Sink sink;
        sink.image = [&](const conformance::Image &image) {
            auto file = image.name;
            std::replace(file.begin(), file.end(), '/', '.');
            file += ".bin";
            std::ofstream pixels(output + "/" + file, std::ios::binary);
            pixels.write(reinterpret_cast<const char *>(image.data.data()), image.data.size());
            if (!pixels) throw std::runtime_error("cannot write " + file);
            index << image.name << '\t' << image.kind << '\t' << image.width << '\t' << image.height << '\t'
                  << image.tolerance << '\t' << file << '\n';
            ++images;
        };
        sink.check = [&](const std::string &name, bool ok, const std::string &detail) {
            checks << name << '\t' << (ok ? "PASS" : "FAIL") << '\t' << detail << '\n' << std::flush;
        };
        sink.log = [&](const std::string &line) { log << line << '\n' << std::flush; };
        sink.frame = [] { if (!appletMainLoop()) throw std::runtime_error("application closed"); };
        failures = conformance::run(*device, sink, {});
        device.reset();
        if (!failures)
        {
            const bool docked = appletGetOperationMode() == AppletOperationMode_Console;
            desc.offscreen = false;
            desc.nativeWindow = nwindowGetDefault();
            desc.width = docked ? 1920 : 1280;
            desc.height = docked ? 1080 : 720;
            device = rhi::createDevice(desc, error);
            if (!device) throw std::runtime_error(error);
            for (unsigned frame = 0; frame < 120; ++frame)
            {
                if (!appletMainLoop()) throw std::runtime_error("application closed during presentation");
                rhi::PassDesc pass;
                pass.clearColor = true;
                pass.clearRgba[frame / 40] = 0.5f;
                device->beginPass(pass);
                device->endPass();
                device->present(rhi::Device::PresentMode::Vsync);
            }
            device.reset();
            checks << "swapchain/present\tPASS\t120 presents\n";
        }
        summary << (failures ? "FAILED " : "DONE ") << images << " images, " << failures << " failures\n";
    }
    catch (const std::exception &error)
    {
        failures = 1;
        summary << "FAILED " << error.what() << '\n';
        std::fprintf(stderr, "[deko3d-tests] %s\n", error.what());
    }
    if (sockets) socketExit();
    return failures != 0;
}
