// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Said Mrigua
//
// SMneg's Nikon camera helper: Nikon's Remote SDK (MAID, "TypeCommon Module") in a process of its own.
//
// It speaks exactly the protocol of src/smneg/camera_helper.py, so SMneg's camera client drives it like the
// gPhoto2 helper:
//   stdin : one JSON object per line   {"id": 7, "op": "preview", "args": {}}
//   stdout: frames  uint32 json_len | uint32 bin_len | json | bin   (little endian; bin = live-view JPEG)
//           a reply has "id" and "result" or "error" {code, message}; an event has "event" and "data".
//   The helper exits when stdin closes (SMneg is gone), after closing the camera.
//
// Nikon's SDK is NOT part of SMneg: this file includes its headers at build time (build.sh, from the SDK the
// user downloaded) and loads its module at run time. Threads follow Nikon's sample: the SDK is driven from one
// worker thread while the main thread runs the CFRunLoop.

#import <Foundation/Foundation.h>
#include <CoreFoundation/CoreFoundation.h>
#include <atomic>
#include <condition_variable>
#include <deque>
#include <map>
#include <mutex>
#include <string>
#include <thread>
#include <unistd.h>
#include <cmath>
#include <vector>

#include "Maid3.h"
#include "Maid3d1.h"

// ------------------------------------------------------------------------------------------------ output
static int g_out = -1;                 // the real stdout, kept for frames only
static std::mutex g_out_lock;

static void write_all(int fd, const void *data, size_t size) {
    const char *p = (const char *)data;
    while (size) {
        ssize_t n = write(fd, p, size);
        if (n <= 0) return;
        p += n;
        size -= (size_t)n;
    }
}

static void send_frame(NSDictionary *message, NSData *binary = nil) {
    NSData *json = [NSJSONSerialization dataWithJSONObject:message options:0 error:nil];
    if (!json) return;
    uint32_t header[2] = {(uint32_t)json.length, (uint32_t)binary.length};   // little endian on Apple CPUs
    std::lock_guard<std::mutex> guard(g_out_lock);
    write_all(g_out, header, sizeof header);
    write_all(g_out, json.bytes, json.length);
    if (binary.length) write_all(g_out, binary.bytes, binary.length);
}

static void send_event(NSString *name, NSDictionary *data) {
    send_frame(@{@"event": name, @"data": data ?: @{}});
}

// ------------------------------------------------------------------------------------------------ SDK entry points
static LPMAIDInitializeSDKProc g_Initialize = NULL;
static LPMAIDFreeSDKProc g_Free = NULL;
static LPMAIDConnectDeviceProc g_Connect = NULL;
static LPMAIDDisconnectDeviceProc g_Disconnect = NULL;
static LPMAIDStartLiveView g_StartLV = NULL;
static LPMAIDStopLiveView g_StopLV = NULL;
static LPMAIDStartShooting g_Shoot = NULL;
static LPMAIDGetCapability g_GetCap = NULL;
static LPMAIDSetCapability g_SetCap = NULL;
static LPMAIDEnumDevices g_EnumDevices = NULL;
static LPMAIDSetLoggingLevel g_SetLogging = NULL;
static LPMAIDStartOperation g_StartOp = NULL;
static LPMAIDSetImageVideoSavePath g_SetSavePath = NULL;    // optional: older modules may not have it

static CFBundleRef g_module = NULL;

static bool load_module(NSString *path, NSString **error) {
    CFURLRef url = CFURLCreateWithFileSystemPath(kCFAllocatorDefault, (__bridge CFStringRef)path,
                                                 kCFURLPOSIXPathStyle, true);
    g_module = CFBundleCreate(kCFAllocatorDefault, url);
    CFRelease(url);
    if (!g_module || !CFBundleLoadExecutable(g_module)) {
        *error = [NSString stringWithFormat:@"Cannot load Nikon's module at %@", path];
        return false;
    }
#define NK_LOAD(var, type, name) var = (type)CFBundleGetFunctionPointerForName(g_module, CFSTR(name)); \
    if (!var) { *error = @"Nikon's module has no " name; return false; }
    NK_LOAD(g_Initialize, LPMAIDInitializeSDKProc, "InitializeSDK")
    NK_LOAD(g_Free, LPMAIDFreeSDKProc, "FreeSDK")
    NK_LOAD(g_Connect, LPMAIDConnectDeviceProc, "ConnectDevice")
    NK_LOAD(g_Disconnect, LPMAIDDisconnectDeviceProc, "DisconnectDevice")
    NK_LOAD(g_StartLV, LPMAIDStartLiveView, "StartLiveView")
    NK_LOAD(g_StopLV, LPMAIDStopLiveView, "StopLiveView")
    NK_LOAD(g_Shoot, LPMAIDStartShooting, "StartShooting")
    NK_LOAD(g_GetCap, LPMAIDGetCapability, "GetCapability")
    NK_LOAD(g_SetCap, LPMAIDSetCapability, "SetCapability")
    NK_LOAD(g_EnumDevices, LPMAIDEnumDevices, "EnumDevices")
    NK_LOAD(g_SetLogging, LPMAIDSetLoggingLevel, "SetLoggingLevel")
    NK_LOAD(g_StartOp, LPMAIDStartOperation, "StartOperation")
#undef NK_LOAD
    g_SetSavePath = (LPMAIDSetImageVideoSavePath)CFBundleGetFunctionPointerForName(g_module,
                                                                                 CFSTR("SetImageVideoSavePath"));
    return true;
}

static NSString *result_text(NKERROR code) {
    switch (code) {
        case kNkMAIDAPIResult_DeviceNotAvailable:
            return @"The camera is busy with another program (quit NX Tether, Camera Control Pro, Nikon Transfer, "
                   @"Webcam Utility)";
        case kNkMAIDAPIResult_OpenSessionFailed: return @"Could not open a session with the camera";
        case kNkMAIDAPIResult_InvalidDeviceID: return @"That camera is no longer connected";
        case kNkMAIDAPIResult_StartLiveViewFailed: return @"The camera refused live view";
        case kNkMAIDAPIResult_DeviceFailed: return @"The camera reported an error";
        case kNkMAIDAPIResult_CapabilityNotSupported: return @"This camera does not have that setting";
        case kNkMAIDAPIResult_OperationNotSupported: return @"The camera does not allow that now";
        case kNkMAIDAPIResult_OutOfRangeValue: return @"The camera refused that value";
        case kNkMAIDAPIResult_InvalidFileSavePath: return @"The folder to save into is not valid";
        case kNkMAIDAPIResult_FileSaveFailed: return @"The picture could not be saved";
        case kNkMAIDAPIResult_InvalidState: return @"The camera is not ready (check focus, card and mode dial)";
        case kNkMAIDAPIResult_InvalidShootingMode:
            return @"The camera refuses a single shot in its present mode: set its release mode to single frame (S) "
                   @"and its photo/movie selector to photo";
        case kNkMAIDAPIResult_InvalidArguments: return @"The camera library refused the request";
        case kNkMAIDResult_UnexpectedError: return @"The camera library reported an unexpected error";
        case kNkMAIDResult_HardwareError: return @"Camera hardware error";
        case kNkMAIDResult_NoMedia: return @"No memory card";
        case kNkMAIDResult_Aborted: return @"Cancelled";
        // what the camera itself answers (Maid3d1.h)
        case kNkMAIDResult_OutOfFocus:
            return @"The camera could not focus, so it did not shoot (focus first, or set manual focus)";
        case kNkMAIDResult_DeviceBusy:
        case kNkMAIDResult_SilentReleaseBusy:
        case kNkMAIDResult_MovieFrameReleaseBusy:
        case kNkMAIDResult_BufferNotReady: return @"The camera is busy";
        case kNkMAIDResult_CaptureDisable:
        case kNkMAIDResult_CaptureFailure: return @"The camera refused to shoot";
        case kNkMAIDResult_MediaFull: return @"The memory card is full";
        case kNkMAIDResult_InvalidMedia:
        case kNkMAIDResult_UnformattedMedia:
        case kNkMAIDResult_MediaNotFormatted:
        case kNkMAIDResult_MediaReadOnly:
        case kNkMAIDResult_MediaAccessError: return @"The camera cannot write to its memory card";
        case kNkMAIDResult_BatteryDontWork:
        case kNkMAIDResult_BatteryExhausted: return @"The camera's battery is empty";
        case kNkMAIDResult_ShutterBulb:
        case kNkMAIDResult_BulbReleaseBusy: return @"The shutter speed is Bulb or Time: set a shutter speed";
        case kNkMAIDResult_ReleaseButtonPressed: return @"The camera's shutter button is held down";
        case kNkMAIDResult_High_Temperature: return @"The camera is too hot";
        case kNkMAIDResult_ZoomLiveView: return @"The camera does not allow that while its live view is magnified";
        case kNkMAIDResult_NotLiveView: return @"The camera's live view is off";
        case kNkMAIDResult_CpxPlaybackMode: return @"The camera is showing pictures: leave playback";
        case kNkMAIDResult_MovieRecordingInProgress: return @"The camera is recording a movie";
        case kNkMAIDResult_DuringUpdate: return @"The camera is updating its firmware";
        default: return [NSString stringWithFormat:@"Nikon SDK error %d", (int)code];
    }
}

// ------------------------------------------------------------------------------------------------ shared state
static std::mutex g_state;
// Value lists of enum settings, kept between reads (the info strip reads often); a CapChange for a setting
// forgets its list.
static std::map<ULONG, NSArray *> g_choices;
static std::mutex g_choices_lock;

static std::condition_variable g_files_cv;
static NSData *g_live_frame = nil;               // latest live-view JPEG
static std::atomic<bool> g_live_on(false);
static std::atomic<double> g_live_requested(0);  // last time a frame was asked for (seconds)
static std::vector<std::string> g_capture_files; // files saved while a capture() waits
static bool g_capturing = false;
static int g_pending_shots = 0;                  // presses (shoot) whose RAW has not arrived yet
static std::string g_save_folder;                // where the SDK saves (ImageSaved gives only the file name)
static bool g_watching = false;
static LPNkMAIDEnumDevices g_devices = NULL;
static LPNkMAIDEnumCapInfo g_caps = NULL;
static ULONG g_device_id = 0;
static bool g_connected = false;
static std::string g_model;

static double now_s() { return [NSDate timeIntervalSinceReferenceDate]; }

static bool is_raw_path(const std::string &path) {
    size_t dot = path.find_last_of('.');
    if (dot == std::string::npos) return false;
    std::string ext = path.substr(dot + 1);
    for (char &c : ext) c = (char)tolower((unsigned char)c);
    return ext == "nef" || ext == "nrw";
}

// ------------------------------------------------------------------------------------------------ save media
// Where a picture goes: the card only (then nothing reaches the computer), SDRAM (straight to the computer) or
// both. Tethering needs the computer: card + SDRAM, so the card still keeps a copy. Put back on disconnect.
static long g_saved_media = -1;

static bool get_unsigned(ULONG cap, ULONG &out) {
    LPVOID value = NULL;
    eNkMAIDDataType type = kNkMAIDDataType_Null;
    NKERROR rc = g_GetCap(cap, kNkSDKGetSettingValue, value, type);
    if (rc != kNkMAIDResult_NoError || !value) {
        if (value) free(value);
        return false;
    }
    out = *(ULONG *)value;
    free(value);
    return true;
}

static bool set_unsigned(ULONG cap, ULONG v) {
    return g_SetCap(cap, &v, kNkMAIDDataType_UnsignedPtr) == kNkMAIDResult_NoError;
}

static void route_pictures_to_computer() {
    ULONG media = 0;
    if (!get_unsigned(kNkMAIDCapability_SaveMedia, media)) return;
    if (media == kNkMAIDSaveMedia_Card_SDRAM || media == kNkMAIDSaveMedia_SDRAM) return;
    g_saved_media = (long)media;
    if (!set_unsigned(kNkMAIDCapability_SaveMedia, kNkMAIDSaveMedia_Card_SDRAM))
        set_unsigned(kNkMAIDCapability_SaveMedia, kNkMAIDSaveMedia_SDRAM);
}

static void restore_save_media() {
    if (g_saved_media >= 0) set_unsigned(kNkMAIDCapability_SaveMedia, (ULONG)g_saved_media);
    g_saved_media = -1;
}

static void *alloc_memory(size_t size) { return malloc(size); }
static void free_memory(void *p) { free(p); }

static void CALLPASCAL CALLBACK event_proc(NKREF, ULONG event, NKPARAM data) {
    switch (event) {
        case kNkMAIDEvent_ImageSaved: {
            std::string path = data ? (const char *)data : "";
            if (data) free((void *)data);
            if (path.empty()) break;
            bool deliver = false;
            const char *waiting = "nobody";
            {
                std::lock_guard<std::mutex> guard(g_state);
                if (path[0] != '/' && !g_save_folder.empty()) path = g_save_folder + "/" + path;
                if (g_capturing) {
                    g_capture_files.push_back(path);
                    waiting = "a capture";
                } else if (g_watching || g_pending_shots > 0 || is_raw_path(path)) {
                    // A RAW nobody waits for (the camera's own shutter with Watch off, or a shot that was given
                    // up) goes to SMneg as well: left in the folder, it stayed unseen.
                    waiting = g_pending_shots > 0 ? "a press" : g_watching ? "Watch" : "nobody (sent all the same)";
                    deliver = true;                                  // SMneg names it and brings it in
                    if (g_pending_shots > 0 && is_raw_path(path)) g_pending_shots--;
                }
                else unlink(path.c_str());                           // a JPEG after its RAW: nobody waits for it
            }
            fprintf(stderr, "saved %s, waited for by %s\n", path.c_str(), waiting);
            g_files_cv.notify_all();
            if (deliver) send_event(@"file_ready", @{@"path": [NSString stringWithUTF8String:path.c_str()]});
            break;
        }
        case kNkMAIDEvent_CapChange:
        case kNkMAIDEvent_CapChangeOperationOnly:
            // What a setting allows changes with the camera's state (mode dial, AF/MF switch, live view):
            // keep the list current, or shutter speed stays "read only" after switching to M (Nikon's sample
            // does the same).
            if (data) {
                const NkMAIDCapInfo *changed = (const NkMAIDCapInfo *)data;
                {
                    std::lock_guard<std::mutex> forget(g_choices_lock);
                    g_choices.erase(changed->ulID);
                }
                std::lock_guard<std::mutex> guard(g_state);
                for (ULONG i = 0; g_caps && i < g_caps->ulCapCount; i++) {
                    if (g_caps->pCapArray[i].ulID != changed->ulID) continue;
                    g_caps->pCapArray[i].ulOperations = changed->ulOperations;
                    if (event == kNkMAIDEvent_CapChange) {
                        g_caps->pCapArray[i].ulType = changed->ulType;
                        g_caps->pCapArray[i].ulVisibility = changed->ulVisibility;
                    }
                    break;
                }
                free((void *)data);
            }
            send_event(@"settings_changed", @{});
            break;
        case kNkMAIDEvent_CapChangeValueOnly:
            send_event(@"settings_changed", @{});
            break;
        case kNkMAIDEvent_DeviceInfoChanged: {
            std::lock_guard<std::mutex> guard(g_state);
            if (g_devices) {
                free(g_devices->pDeviceData);
                free(g_devices);
                g_devices = NULL;
            }
            g_EnumDevices(g_devices, NULL, NULL);
            if (g_connected && g_devices) {
                bool present = false;
                for (ULONG i = 0; i < g_devices->ulElements; i++)
                    if (g_devices->pDeviceData[i].ID == g_device_id) present = true;
                if (!present) {
                    g_connected = false;
                    g_watching = false;
                    send_event(@"watch_stopped", @{@"message": @"The camera was disconnected"});
                }
            }
            break;
        }
        case kNkMAIDEvent_StorageFull_ImageNotSaved:
            send_event(@"download_failed", @{@"name": @"picture", @"message": @"The card or the disk is full"});
            break;
        case kNkMAIDEvent_AcquireFailed_ImageNotSaved:
            send_event(@"download_failed", @{@"name": @"picture", @"message": @"The picture could not be transferred"});
            break;
        default:
            break;
    }
}

static NKERROR CALLPASCAL CALLBACK data_proc(NKREF, LPVOID, LPVOID) { return kNkMAIDResult_NoError; }
static void CALLPASCAL CALLBACK progress_proc(ULONG, ULONG, NKREF, ULONG, ULONG) {}
static ULONG CALLPASCAL CALLBACK ui_request_proc(NKREF, LPNkMAIDUIRequestInfo) { return kNkMAIDUIRequestResult_None; }

static std::atomic<unsigned> g_lv_total_w(0), g_lv_total_h(0);   // the frame's coordinate space (whole image)

// Where things are in the latest live-view frame, in the whole image's coordinates (TotalW x TotalH): the part
// shown (the whole image, or the magnified window) and the camera's AF frame. Guarded by g_state.
struct LiveGeometry {
    unsigned total_w = 0, total_h = 0;
    unsigned disp_cx = 0, disp_cy = 0, disp_w = 0, disp_h = 0;
    unsigned af_cx = 0, af_cy = 0, af_w = 0, af_h = 0;
    int focused = -1, af_drive = -1;
};
static LiveGeometry g_geometry;

static unsigned size_value(const SIZEINFO &v, unsigned plausible_max) {
    unsigned little = v.uiSize;
    unsigned big = ((unsigned)(unsigned char)v.cSize[0] << 8) | (unsigned char)v.cSize[1];
    if (little && little <= plausible_max) return little;
    return big <= plausible_max ? big : 0;
}

static void CALLPASCAL CALLBACK live_view_proc(NKREF, LPNkMAIDLiveViewData frame) {
    if (!frame) return;
    unsigned w = size_value(frame->stLiveViewHeader.m_TotalW, 20000);
    unsigned h = size_value(frame->stLiveViewHeader.m_TotalH, 20000);
    if (w && h) {
        g_lv_total_w = w;
        g_lv_total_h = h;
    }
    const NKMAIDLiveViewHeader &header = frame->stLiveViewHeader;
    LiveGeometry geometry;
    geometry.total_w = w;
    geometry.total_h = h;
    geometry.disp_w = size_value(header.m_DispAreaW, 20000);
    geometry.disp_h = size_value(header.m_DispAreaH, 20000);
    geometry.disp_cx = size_value(header.m_DispCenterW, 20000);
    geometry.disp_cy = size_value(header.m_DispCenterH, 20000);
    geometry.af_w = size_value(header.m_AFFrameSizeW, 20000);
    geometry.af_h = size_value(header.m_AFFrameSizeH, 20000);
    geometry.af_cx = size_value(header.m_AFCenterW, 20000);
    geometry.af_cy = size_value(header.m_AFCenterH, 20000);
    geometry.focused = (unsigned char)header.m_cFocused;
    geometry.af_drive = (unsigned char)header.m_cAFDriveStatus;
    if (frame->pImageData && frame->ulLvImageSize) {
        NSData *jpeg = [NSData dataWithBytes:frame->pImageData length:frame->ulLvImageSize];
        std::lock_guard<std::mutex> guard(g_state);
        g_live_frame = jpeg;
        g_geometry = geometry;
    }
    if (frame->pImageData) free(frame->pImageData);
    free(frame);
}

// ------------------------------------------------------------------------------------------------ settings
struct Setting { const char *name; ULONG cap; const char *label; };
static const Setting kSettings[] = {
    {"iso", kNkMAIDCapability_Sensitivity, "ISO sensitivity"},
    {"shutterspeed", kNkMAIDCapability_ShutterSpeed, "Shutter speed"},
    {"f-number", kNkMAIDCapability_Aperture, "Aperture"},
    {"imagequality", kNkMAIDCapability_CompressionLevel, "Image quality"},
    {"whitebalance", kNkMAIDCapability_WBMode, "White balance"},
};

static const NkMAIDCapInfo *cap_info(ULONG cap) {
    if (!g_caps) return NULL;
    for (ULONG i = 0; i < g_caps->ulCapCount; i++)
        if (g_caps->pCapArray[i].ulID == cap) return &g_caps->pCapArray[i];
    return NULL;
}

// A setting by name: one of kSettings' short names, or "cap:0x8305" for any capability the camera lists.
static bool resolve_setting(NSString *name, ULONG &cap, NSString **label) {
    for (const Setting &s : kSettings)
        if ([name isEqualToString:@(s.name)]) { cap = s.cap; *label = @(s.label); return true; }
    if ([name hasPrefix:@"cap:"]) {
        unsigned value = 0;
        NSScanner *scanner = [NSScanner scannerWithString:[name substringFromIndex:4]];
        if ([scanner scanHexInt:&value] && cap_info(value)) {
            cap = value;
            const NkMAIDCapInfo *info = cap_info(value);
            *label = [NSString stringWithUTF8String:(const char *)info->szDescription] ?: name;
            return true;
        }
    }
    return false;
}

static const Setting *find_setting(NSString *name) {
    for (const Setting &s : kSettings)
        if ([name isEqualToString:@(s.name)]) return &s;
    return NULL;
}

static ULONG cap_operations(ULONG cap) {
    if (!g_caps) return 0;
    for (ULONG i = 0; i < g_caps->ulCapCount; i++)
        if (g_caps->pCapArray[i].ulID == cap) return g_caps->pCapArray[i].ulOperations;
    return 0;
}

// Choices of a packed-string enum ("1/60", "100", "F8" …): NUL-terminated strings back to back. For this array
// type ulElements is the total length in BYTES (Nikon's sample walks it that way), not the number of strings.
static NSArray<NSString *> *packed_strings(const NkMAIDEnum &e) {
    NSMutableArray *out = [NSMutableArray array];
    const char *base = (const char *)e.pData;
    for (ULONG offset = 0; base && offset < e.ulElements;) {
        const char *s = base + offset;
        size_t length = strnlen(s, e.ulElements - offset);
        [out addObject:[[NSString alloc] initWithBytes:s length:length encoding:NSUTF8StringEncoding] ?: @""];
        offset += (ULONG)length + 1;
    }
    return out;
}

// ------------------------------------------------------------------------------------------------ value names
struct NkName { ULONG cap; ULONG value; const char *name; };
#if __has_include("nikon_names.inc")
#include "nikon_names.inc"                        // generated by gen_names.py from the SDK's Maid3d1.h
#else
static const NkName kNikonNames[] = {{0, 0, ""}};
#endif

static NSString *value_name(ULONG cap, ULONG value) {
    for (const NkName &n : kNikonNames)
        if (n.cap == cap && n.value == value && n.name[0]) return @(n.name);
    return [NSString stringWithFormat:@"%u", (unsigned)value];
}

static ULONG enum_code(const NkMAIDEnum &e, ULONG i) {
    if (e.wPhysicalBytes == 1) return ((UCHAR *)e.pData)[i];
    if (e.wPhysicalBytes == 2) return ((UWORD *)e.pData)[i];
    return ((ULONG *)e.pData)[i];
}

static NSString *range_text(double v) {
    if (fabs(v) < 1e-9) v = 0;
    NSString *t = [NSString stringWithFormat:@"%.2f", v];
    while ([t hasSuffix:@"0"]) t = [t substringToIndex:t.length - 1];
    if ([t hasSuffix:@"."]) t = [t substringToIndex:t.length - 1];
    return v > 0 ? [@"+" stringByAppendingString:t] : t;
}

static NSArray *range_choices(const NkMAIDRange &r) {
    NSMutableArray *out = [NSMutableArray array];
    if (r.ulSteps < 2 || r.ulSteps > 400) return out;
    for (ULONG i = 0; i < r.ulSteps; i++)
        [out addObject:range_text(r.lfLower + (r.lfUpper - r.lfLower) * i / (r.ulSteps - 1))];
    return out;
}

// ------------------------------------------------------------------------------------------------ one setting
// Enum (text, or codes named from Nikon's header), Range (e.g. exposure compensation) and Boolean settings.
static NSDictionary *get_setting(NSString *name, NSString **error) {
    ULONG capId = 0;
    NSString *label = nil;
    if (!resolve_setting(name, capId, &label)) {
        *error = [NSString stringWithFormat:@"%@ is not a setting of this camera", name];
        return nil;
    }
    const NkMAIDCapInfo *info = cap_info(capId);
    ULONG ops = info ? info->ulOperations : 0;
    if (!(ops & kNkMAIDCapOperation_Get)) { *error = @"This camera does not have that setting"; return nil; }
    LPVOID value = NULL;
    eNkMAIDDataType type = kNkMAIDDataType_Null;
    NSArray *choices = @[];
    NSString *current = @"";
    NSString *kind = @"MENU";
    NKERROR rc;
    if (info->ulType == kNkMAIDCapType_Enum) {
        rc = g_GetCap(capId, (ops & kNkMAIDCapOperation_GetArray) ? kNkSDKGetSettingSupportedValueArray
                                                                   : kNkSDKGetSettingValue, value, type);
        if (rc != kNkMAIDResult_NoError || !value || type != kNkMAIDDataType_EnumPtr) {
            if (value) free(value);
            *error = result_text(rc);
            return nil;
        }
        NkMAIDEnum e = *(NkMAIDEnum *)value;
        if (e.ulType == kNkMAIDArrayType_PackedString) {
            choices = packed_strings(e);
        } else if (e.pData && (e.ulType == kNkMAIDArrayType_Unsigned || e.ulType == kNkMAIDArrayType_Integer)
                   && (e.wPhysicalBytes == 1 || e.wPhysicalBytes == 2 || e.wPhysicalBytes == 4)) {
            NSMutableArray *names = [NSMutableArray array];
            for (ULONG i = 0; i < e.ulElements; i++) [names addObject:value_name(capId, enum_code(e, i))];
            choices = names;
        }
        if (e.ulValue < choices.count) current = choices[e.ulValue];
        if (e.pData) free(e.pData);
        if ((ops & kNkMAIDCapOperation_GetArray) && choices.count) {
            std::lock_guard<std::mutex> guard(g_choices_lock);
            g_choices[capId] = choices;
        }
    } else if (info->ulType == kNkMAIDCapType_Range) {
        kind = @"RANGE";
        rc = g_GetCap(capId, kNkSDKGetSettingValue, value, type);
        if (rc != kNkMAIDResult_NoError || !value || type != kNkMAIDDataType_RangePtr) {
            if (value) free(value);
            *error = result_text(rc);
            return nil;
        }
        NkMAIDRange r = *(NkMAIDRange *)value;
        choices = range_choices(r);
        current = r.ulSteps >= 2 && r.ulValueIndex < choices.count ? choices[r.ulValueIndex] : range_text(r.lfValue);
    } else if (info->ulType == kNkMAIDCapType_Boolean) {
        kind = @"TOGGLE";
        rc = g_GetCap(capId, kNkSDKGetSettingValue, value, type);
        if (rc != kNkMAIDResult_NoError || !value) {
            if (value) free(value);
            *error = result_text(rc);
            return nil;
        }
        choices = @[@"Off", @"On"];
        current = *(UCHAR *)value ? @"On" : @"Off";
    } else {
        *error = @"This kind of setting cannot be shown";
        return nil;
    }
    if (value) free(value);
    return @{@"name": name, @"label": label, @"kind": kind, @"current": current, @"choices": choices,
             @"readonly": @(!(ops & kNkMAIDCapOperation_Set))};
}

static NSDictionary *set_setting(NSString *name, NSString *wanted, NSString **error) {
    NSDictionary *now = get_setting(name, error);
    if (!now) return nil;
    NSUInteger index = [now[@"choices"] indexOfObject:wanted];
    if (index == NSNotFound) { *error = [NSString stringWithFormat:@"The camera does not offer %@", wanted]; return nil; }
    ULONG capId = 0;
    NSString *label = nil;
    resolve_setting(name, capId, &label);
    const NkMAIDCapInfo *info = cap_info(capId);
    LPVOID value = NULL;
    eNkMAIDDataType type = kNkMAIDDataType_Null;
    NKERROR rc;
    if (info->ulType == kNkMAIDCapType_Boolean) {
        UCHAR flag = index == 1;
        rc = g_SetCap(capId, &flag, kNkMAIDDataType_BooleanPtr);
    } else {
        rc = g_GetCap(capId, kNkSDKGetSettingValue, value, type);
        if (rc != kNkMAIDResult_NoError || !value) {
            if (value) free(value);
            *error = result_text(rc);
            return nil;
        }
        if (info->ulType == kNkMAIDCapType_Range) {
            NkMAIDRange r = *(NkMAIDRange *)value;
            free(value);
            r.ulValueIndex = (ULONG)index;
            r.lfValue = r.lfLower + (r.lfUpper - r.lfLower) * index / (r.ulSteps - 1);
            rc = g_SetCap(capId, &r, kNkMAIDDataType_RangePtr);
        } else {
            NkMAIDEnum e = *(NkMAIDEnum *)value;
            free(e.pData);
            free(value);
            e.ulValue = (ULONG)index;
            e.pData = NULL;
            rc = g_SetCap(capId, &e, kNkMAIDDataType_EnumPtr);
        }
    }
    if (rc != kNkMAIDResult_NoError) { *error = result_text(rc); return nil; }
    return get_setting(name, error);
}

// ------------------------------------------------------------------------------------------------ all settings
// Every setting the camera lists that a person can read and choose: enums (text, or named codes), ranges with
// steps (exposure compensation …) and on/off switches. Settings with no readable values are left out.
static NSArray *list_settings() {
    NSMutableArray *out = [NSMutableArray array];
    if (!g_caps) return out;
    for (ULONG i = 0; i < g_caps->ulCapCount; i++) {
        const NkMAIDCapInfo &info = g_caps->pCapArray[i];
        if (info.ulVisibility & (kNkMAIDCapVisibility_Hidden | kNkMAIDCapVisibility_Invalid)) continue;
        if (!(info.ulOperations & kNkMAIDCapOperation_Get)) continue;
        if (info.ulType != kNkMAIDCapType_Enum && info.ulType != kNkMAIDCapType_Range &&
            info.ulType != kNkMAIDCapType_Boolean)
            continue;
        NSString *error = nil;
        NSDictionary *setting = get_setting([NSString stringWithFormat:@"cap:0x%X", (unsigned)info.ulID], &error);
        if (setting && [setting[@"choices"] count] > 1) [out addObject:setting];
    }
    return out;
}

static bool cap_settable(ULONG cap) {
    std::lock_guard<std::mutex> guard(g_state);
    return (cap_operations(cap) & kNkMAIDCapOperation_Set) != 0;
}

// ------------------------------------------------------------------------------------------------ camera info
// What the camera reports about itself, for the Camera window's info strip. Capability numbers as the Z bodies
// list them (the SDK header does not name all of them).
static const ULONG kCapBattery = 0x0030;           // Battery Level (%)
static const ULONG kCapExposureStatus = 0x810B;    // metering: EV over / under
static const ULONG kCapMetering = 0x8116;          // MeteringMode
static const ULONG kCapFocalLength = 0x8123;       // Focal Length (mm)
static const ULONG kCapLensInfo = 0x8144;          // Lens Information
static const ULONG kCapBuffer = 0x818F;            // Remain Continuous Shooting Count
static const ULONG kCapAngleLevel = 0x8271;        // Angle Level (roll, degrees)
static const ULONG kCapAngleLevelPitch = 0x8296;   // Angle Level Pitch
static const ULONG kCapAngleLevelYaw = 0x8297;     // Angle Level Yaw
static const ULONG kCapRemainInMedia = 0x8295;     // Remain Count In Media

// A capability's current value as text, whatever its type; nil when the camera does not answer now.
static NSString *cap_text(ULONG cap) {
    const NkMAIDCapInfo *info = cap_info(cap);
    if (!info || !(info->ulOperations & kNkMAIDCapOperation_Get)) return nil;
    if (info->ulType == kNkMAIDCapType_Enum) {
        NSArray *known = nil;
        {
            std::lock_guard<std::mutex> guard(g_choices_lock);
            auto found = g_choices.find(cap);
            if (found != g_choices.end()) known = found->second;
        }
        if (known) {                     // only the current index: much faster than the whole list
            LPVOID value = NULL;
            eNkMAIDDataType type = kNkMAIDDataType_Null;
            NSString *text = nil;
            if (g_GetCap(cap, kNkSDKGetSettingValue, value, type) == kNkMAIDResult_NoError && value &&
                type == kNkMAIDDataType_EnumPtr) {
                NkMAIDEnum e = *(NkMAIDEnum *)value;
                if (e.ulValue < known.count) text = known[e.ulValue];
                if (e.pData) free(e.pData);
            }
            if (value) free(value);
            if (text) return text;
        }
    }
    if (info->ulType == kNkMAIDCapType_Enum || info->ulType == kNkMAIDCapType_Boolean) {
        NSString *error = nil;
        NSDictionary *setting = get_setting([NSString stringWithFormat:@"cap:0x%X", (unsigned)cap], &error);
        return setting[@"current"];
    }
    LPVOID value = NULL;
    eNkMAIDDataType type = kNkMAIDDataType_Null;
    if (g_GetCap(cap, kNkSDKGetSettingValue, value, type) != kNkMAIDResult_NoError || !value) {
        if (value) free(value);
        return nil;
    }
    NSString *text = nil;
    switch (type) {
        case kNkMAIDDataType_IntegerPtr: text = [NSString stringWithFormat:@"%d", (int)*(SLONG *)value]; break;
        case kNkMAIDDataType_UnsignedPtr: text = [NSString stringWithFormat:@"%u", (unsigned)*(ULONG *)value]; break;
        case kNkMAIDDataType_FloatPtr: text = [NSString stringWithFormat:@"%.2f", (double)*(DOUB_P *)value]; break;
        case kNkMAIDDataType_RangePtr: text = [NSString stringWithFormat:@"%g", (double)((NkMAIDRange *)value)->lfValue]; break;
        case kNkMAIDDataType_StringPtr:
            text = [NSString stringWithUTF8String:(const char *)((NkMAIDString *)value)->str] ?: @"";
            text = [text stringByTrimmingCharactersInSet:[NSCharacterSet whitespaceAndNewlineCharacterSet]];
            break;
        default: break;
    }
    free(value);
    return text.length ? text : nil;
}

static NSDictionary *camera_info(NSArray *keys) {
    NSMutableDictionary *out = [NSMutableDictionary dictionary];
    out[@"model"] = @(g_model.c_str());
    struct { NSString *key; ULONG cap; } items[] = {
        {@"battery", kCapBattery}, {@"shots_left", kCapRemainInMedia}, {@"buffer", kCapBuffer},
        {@"lens", kCapLensInfo}, {@"focal_length", kCapFocalLength}, {@"exposure_status", kCapExposureStatus},
        {@"level", kCapAngleLevel}, {@"level_pitch", kCapAngleLevelPitch}, {@"level_yaw", kCapAngleLevelYaw},
        {@"metering", kCapMetering},
        {@"exposure_mode", kNkMAIDCapability_ExposureMode}, {@"shutter", kNkMAIDCapability_ShutterSpeed},
        {@"aperture", kNkMAIDCapability_Aperture}, {@"iso", kNkMAIDCapability_Sensitivity},
        {@"exposure_comp", kNkMAIDCapability_ExposureComp}, {@"white_balance", kNkMAIDCapability_WBMode},
        {@"quality", kNkMAIDCapability_CompressionLevel}, {@"picture_control", kNkMAIDCapability_PictureControl},
    };
    for (auto &item : items) {
        if (keys.count && ![keys containsObject:item.key]) continue;      // only what was asked for
        NSString *text = cap_text(item.cap);
        if (text) out[item.key] = text;
    }
    return out;
}

static NSString *autofocus() {
    // Z bodies focus through ContrastAF: Start, then its status says OK / OutOfFocus / Busy.
    if (cap_info(kNkMAIDCapability_ContrastAF)) {
        if (!set_unsigned(kNkMAIDCapability_ContrastAF, kNkMAIDContrastAF_Start))
            return @"The camera cannot focus now: set the lens and the camera's focus mode to AF, and turn live view on";
        double until = now_s() + 6.0;
        while (now_s() < until) {
            usleep(100000);
            ULONG state = 0;
            if (!get_unsigned(kNkMAIDCapability_ContrastAF, state)) break;
            if (state == kNkMAIDContrastAF_OK) return nil;
            if (state == kNkMAIDContrastAF_OutOfFocus) return @"The camera could not find focus";
        }
        return nil;
    }
    NKERROR rc = g_StartOp(kNkMAIDCapability_AutoFocus, NULL, NULL);
    if (rc == kNkMAIDResult_NoError) return nil;
    return @"The camera cannot focus now: set the lens and the camera's focus mode to AF";
}

static NSDictionary *geometry_dict() {
    LiveGeometry g;
    {
        std::lock_guard<std::mutex> guard(g_state);
        g = g_geometry;
    }
    if (!g.total_w || !g.total_h) return @{};
    return @{@"total": @[@(g.total_w), @(g.total_h)],
             @"display": @[@(g.disp_cx), @(g.disp_cy), @(g.disp_w), @(g.disp_h)],
             @"af": @[@(g.af_cx), @(g.af_cy), @(g.af_w), @(g.af_h)],
             @"focused": @(g.focused), @"af_drive": @(g.af_drive)};
}

// Click to focus: (x, y) is a point of the picture SMneg shows (0..1), which is the magnified window while the
// camera magnifies. The camera's focus point (ContrastAFArea, whole-image coordinates) moves there, then the
// camera focuses (when `af`). The camera honours the point in its Single-point, Pinpoint, Wide-area and similar
// AF-area modes; in Auto-area it chooses for itself.
static NSString *focus_at(double x, double y, bool af) {
    if (!cap_info(kNkMAIDCapability_ContrastAFArea)) return @"This camera cannot move its focus point from the computer";
    LiveGeometry g;
    {
        std::lock_guard<std::mutex> guard(g_state);
        g = g_geometry;
    }
    if (!g.total_w || !g.total_h) return @"Turn live view on first";
    bool shown = g.disp_w && g.disp_h && g.disp_cx && g.disp_cy;
    double area_w = shown ? g.disp_w : g.total_w, area_h = shown ? g.disp_h : g.total_h;
    double left = shown ? g.disp_cx - area_w / 2.0 : 0.0, top = shown ? g.disp_cy - area_h / 2.0 : 0.0;
    NkMAIDPoint point;
    point.x = (SLONG)fmin(fmax(left + fmin(fmax(x, 0.0), 1.0) * area_w, 0.0), g.total_w - 1.0);
    point.y = (SLONG)fmin(fmax(top + fmin(fmax(y, 0.0), 1.0) * area_h, 0.0), g.total_h - 1.0);
    NKERROR rc = g_SetCap(kNkMAIDCapability_ContrastAFArea, &point, kNkMAIDDataType_PointPtr);
    if (rc != kNkMAIDResult_NoError)
        return @"The camera did not move its focus point: set its AF-area mode to Single-point, Pinpoint or "
               @"Wide-area (in Auto-area it picks the point itself)";
    return af ? autofocus() : nil;
}

// Drive the focus ring from the computer (lens on MF is fine): `steps` toward the closest distance (near) or
// toward infinity (far).
// The camera lists 0x8248 as "MFDriveStep" (a range: how far one MFDrive moves); the SDK's header names no constant.
static const ULONG kCapMFDriveStep = kNkMAIDCapability_MFDrive - 1;

static NSString *focus_drive(bool near, double steps) {
    if (!cap_info(kNkMAIDCapability_MFDrive)) return @"This camera cannot drive the focus from the computer";
    LPVOID value = NULL;
    eNkMAIDDataType type = kNkMAIDDataType_Null;
    if (g_GetCap(kCapMFDriveStep, kNkSDKGetSettingValue, value, type) == kNkMAIDResult_NoError && value &&
        type == kNkMAIDDataType_RangePtr) {
        NkMAIDRange r = *(NkMAIDRange *)value;
        r.lfValue = fmin(fmax(steps, r.lfLower), r.lfUpper);
        if (r.ulSteps >= 2)
            r.ulValueIndex = (ULONG)llround((r.lfValue - r.lfLower) / (r.lfUpper - r.lfLower) * (r.ulSteps - 1));
        g_SetCap(kCapMFDriveStep, &r, kNkMAIDDataType_RangePtr);
    }
    if (value) free(value);
    ULONG direction = near ? kNkMAIDMFDrive_InfinityToClosest : kNkMAIDMFDrive_ClosestToInfinity;
    if (!set_unsigned(kNkMAIDCapability_MFDrive, direction))
        return @"The camera refused to move the focus (turn live view on)";
    return nil;
}

// Set an enum setting to the value whose CODE is `code` (not its index).
static NKERROR set_enum_code(ULONG cap, ULONG code) {
    LPVOID value = NULL;
    eNkMAIDDataType type = kNkMAIDDataType_Null;
    NKERROR rc = g_GetCap(cap, kNkSDKGetSettingSupportedValueArray, value, type);
    if (rc != kNkMAIDResult_NoError || !value || type != kNkMAIDDataType_EnumPtr) {
        if (value) free(value);
        return rc != kNkMAIDResult_NoError ? rc : kNkMAIDAPIResult_CapabilityNotSupported;
    }
    NkMAIDEnum e = *(NkMAIDEnum *)value;
    free(value);
    long index = -1;
    for (ULONG i = 0; e.pData && i < e.ulElements; i++)
        if (enum_code(e, i) == code) { index = (long)i; break; }
    if (e.pData) free(e.pData);
    if (index < 0) return kNkMAIDAPIResult_OutOfRangeValue;
    e.ulValue = (ULONG)index;
    e.pData = NULL;
    return g_SetCap(cap, &e, kNkMAIDDataType_EnumPtr);
}

// Magnify live view around (x, y) (0..1 of the whole frame): "fit" for the whole frame, "2", "4" or "8" for
// how much. Z bodies magnify a window of the live-view image (LiveViewZoomArea: its width, the smaller the
// stronger) around the focus point (ContrastAFArea), so the point moves there first; the AF button then focuses
// on what is magnified.
static NSString *zoom(double x, double y, NSString *level) {
    if (!cap_info(kNkMAIDCapability_LiveViewZoomArea)) return @"This camera cannot magnify its live view";
    if ([level isEqualToString:@"fit"]) {
        NKERROR rc = set_enum_code(kNkMAIDCapability_LiveViewZoomArea, kNkMAIDLiveViewZoomArea_0);
        return rc == kNkMAIDResult_NoError ? nil : result_text(rc);
    }
    unsigned w = g_lv_total_w, h = g_lv_total_h;
    if (w && h && cap_info(kNkMAIDCapability_ContrastAFArea)) {
        NkMAIDPoint point;
        point.x = (SLONG)(fmin(fmax(x, 0.0), 1.0) * w);
        point.y = (SLONG)(fmin(fmax(y, 0.0), 1.0) * h);
        g_SetCap(kNkMAIDCapability_ContrastAFArea, &point, kNkMAIDDataType_PointPtr);    // best effort
    }
    // the window the camera offers whose width is closest to (live-view width / factor)
    LPVOID value = NULL;
    eNkMAIDDataType type = kNkMAIDDataType_Null;
    NKERROR rc = g_GetCap(kNkMAIDCapability_LiveViewZoomArea, kNkSDKGetSettingSupportedValueArray, value, type);
    if (rc != kNkMAIDResult_NoError || !value || type != kNkMAIDDataType_EnumPtr) {
        if (value) free(value);
        return result_text(rc);
    }
    NkMAIDEnum e = *(NkMAIDEnum *)value;
    free(value);
    // The codes are the width of the magnified window in the whole image's pixels (Z 8: 2048, 1024, 512, 256 of
    // 8256, i.e. x4, x8, x16, x32): the window closest to (image width / factor).
    double factor = fmax([level doubleValue], 1.5);
    double wanted = (w ? (double)w : 8256.0) / factor;
    ULONG best = 0;
    double best_gap = 1e9;
    for (ULONG i = 0; e.pData && i < e.ulElements; i++) {
        ULONG code = enum_code(e, i);
        if (code == 0) continue;
        double gap = fabs((double)code - wanted);
        if (gap < best_gap) { best_gap = gap; best = code; }
    }
    if (e.pData) free(e.pData);
    if (!best) return @"This camera offers no magnification now (turn live view on)";
    rc = set_enum_code(kNkMAIDCapability_LiveViewZoomArea, best);
    return rc == kNkMAIDResult_NoError ? nil : result_text(rc);
}

// ------------------------------------------------------------------------------------------------ operations
static NSArray *detect_cameras() {
    std::lock_guard<std::mutex> guard(g_state);
    if (g_devices) {
        free(g_devices->pDeviceData);
        free(g_devices);
        g_devices = NULL;
    }
    g_EnumDevices(g_devices, NULL, NULL);
    NSMutableArray *out = [NSMutableArray array];
    for (ULONG i = 0; g_devices && i < g_devices->ulElements; i++) {
        NkMAIDDeviceInfo &d = g_devices->pDeviceData[i];
        [out addObject:@{@"model": [NSString stringWithUTF8String:d.Name] ?: @"Nikon",
                         @"port": [NSString stringWithFormat:@"nikon:%u", (unsigned)d.ID],
                         @"available": @(d.Availability)}];
    }
    return out;
}

static NSDictionary *connect_camera(NSString *port, NSString **error) {
    NSArray *cameras = detect_cameras();
    NSDictionary *chosen = nil;
    for (NSDictionary *c in cameras) {
        if (port.length && ![c[@"port"] isEqualToString:port]) continue;
        if (![c[@"available"] boolValue]) continue;
        chosen = c;
        break;
    }
    if (!chosen) {
        *error = cameras.count ? @"The camera is used by another program: quit NX Tether, Camera Control Pro, "
                                  @"Nikon Transfer and Webcam Utility, then Connect again"
                               : @"No Nikon camera found. Connect it by USB and switch it on.";
        return nil;
    }
    ULONG id = (ULONG)[[chosen[@"port"] substringFromIndex:6] longLongValue];
    if (g_connected) g_Disconnect();
    if (g_caps) {
        free(g_caps->pCapArray);
        free(g_caps);
        g_caps = NULL;
    }
    NKERROR rc = g_Connect(id, &g_caps);
    if (rc != kNkMAIDResult_NoError) { *error = result_text(rc); return nil; }
    {
        std::lock_guard<std::mutex> guard(g_choices_lock);
        g_choices.clear();
    }
    g_device_id = id;
    g_connected = true;
    route_pictures_to_computer();
    g_model = [chosen[@"model"] UTF8String];
    return @{@"model": chosen[@"model"], @"port": chosen[@"port"]};
}

// Where the SDK saves what the camera takes without being asked (its own shutter, a cable release). It keeps the
// folder of the last shot it was asked for; told nothing else, such a picture lands there (or in the SDK's own
// default) while SMneg looks in the folder it gave for Watch.
static void set_save_folder(NSString *folder) {
    [[NSFileManager defaultManager] createDirectoryAtPath:folder withIntermediateDirectories:YES attributes:nil error:nil];
    {
        std::lock_guard<std::mutex> guard(g_state);
        g_save_folder = folder.fileSystemRepresentation;
    }
    if (!g_SetSavePath) return;
    NKERROR rc = g_SetSavePath(folder.fileSystemRepresentation, folder.fileSystemRepresentation);
    if (rc != kNkMAIDResult_NoError)
        fprintf(stderr, "save folder: SetImageVideoSavePath -> %d (%s)\n", (int)rc, result_text(rc).UTF8String);
}

static void stop_live_view() {
    if (g_live_on.exchange(false)) g_StopLV(NULL, NULL);
}

static void disconnect_camera() {
    stop_live_view();
    {
        std::lock_guard<std::mutex> guard(g_state);
        g_watching = false;
    }
    if (g_connected) {
        restore_save_media();
        g_Disconnect();
    }
    g_connected = false;
}

static NSData *live_frame(NSString **error) {
    g_live_requested = now_s();
    if (!g_live_on) {
        NKERROR rc = g_StartLV(NULL, NULL);
        if (rc != kNkMAIDResult_NoError && rc != kNkMAIDAPIResult_LiveViewAlreadyStarted) {
            *error = result_text(rc);
            return nil;
        }
        g_live_on = true;
    }
    double until = now_s() + 3.0;
    while (now_s() < until) {
        {
            std::lock_guard<std::mutex> guard(g_state);
            if (g_live_frame) {
                NSData *frame = g_live_frame;
                g_live_frame = nil;        // the next request waits for a newer frame
                return frame;
            }
        }
        usleep(5000);
    }
    *error = @"No live-view picture from the camera";
    return nil;
}

// A service shot (a test exposure, the film base, the flat field) is only wanted on the computer: for its
// time the camera saves to SDRAM alone, so hundreds of test shots do not fill the card. Returns the setting to
// put back, or -1 when nothing was changed (the camera refused: the shot then goes to the card as before).
static long skip_card() {
    ULONG media = 0;
    if (!get_unsigned(kNkMAIDCapability_SaveMedia, media) || media == kNkMAIDSaveMedia_SDRAM) return -1;
    if (!set_unsigned(kNkMAIDCapability_SaveMedia, kNkMAIDSaveMedia_SDRAM)) {
        fprintf(stderr, "capture: the camera keeps saving to its card (SDRAM only was refused)\n");
        return -1;
    }
    return (long)media;
}

// The camera's release mode is continuous, self-timer...: it refuses a single shot at once, before the shutter.
// SMneg takes one frame at a time, so the release mode is set to single frame and the shot is asked again (the
// camera keeps single frame afterwards). Returns the result of the last try.
static NKERROR shoot_as_single_frame(MAIDShootingStructure &shot, const char *who) {
    NKERROR rc = kNkMAIDAPIResult_InvalidShootingMode;
    NKERROR set = set_enum_code(kNkMAIDCapability_ShootingMode, eNkMAIDShootingMode_S);
    fprintf(stderr, "%s: release mode not single frame; set to single frame -> %d\n", who, (int)set);
    if (set != kNkMAIDResult_NoError) return rc;
    double again = now_s();
    do {
        usleep(200000);
        rc = g_Shoot(shot, NULL, NULL);
    } while ((rc == kNkMAIDAPIResult_InvalidState || rc == kNkMAIDAPIResult_InvalidShootingMode)
             && now_s() - again < 3.0);
    return rc;
}

static NSDictionary *capture(NSString *incoming, bool card, NSString **error) {
    long media_before = card ? -1 : skip_card();
    struct PutBack {
        long media;
        ~PutBack() { if (media >= 0) set_unsigned(kNkMAIDCapability_SaveMedia, (ULONG)media); }
    } put_back{media_before};
    [[NSFileManager defaultManager] createDirectoryAtPath:incoming withIntermediateDirectories:YES attributes:nil error:nil];
    MAIDShootingStructure shot;
    memset(&shot, 0, sizeof shot);
    shot.ShootingType = kNkSDKShootingTypeSingle;
    strlcpy(shot.ImageSavePath, incoming.fileSystemRepresentation, sizeof shot.ImageSavePath);
    {
        std::lock_guard<std::mutex> guard(g_state);
        g_capture_files.clear();
        g_capturing = true;
        g_save_folder = incoming.fileSystemRepresentation;
    }
    // Right after a shot the camera is still writing it (to its card too): it answers "invalid state" for a
    // moment. Wait for it instead of failing, as a cable release would.
    double asked = now_s();
    NKERROR rc = g_Shoot(shot, NULL, NULL);          // synchronous: returns once the shot is taken
    while (rc == kNkMAIDAPIResult_InvalidState && now_s() - asked < 5.0) {
        usleep(150000);
        rc = g_Shoot(shot, NULL, NULL);
    }
    if (rc == kNkMAIDAPIResult_InvalidShootingMode) rc = shoot_as_single_frame(shot, "capture");
    double started = asked;
    double exposed = now_s();
    if (rc != kNkMAIDResult_NoError) {
        std::lock_guard<std::mutex> guard(g_state);
        g_capturing = false;
        fprintf(stderr, "capture: StartShooting -> %d after %.2f s\n", (int)rc, exposed - asked);
        *error = result_text(rc);
        return nil;
    }
    // Files arrive through ImageSaved (two for RAW+JPEG). SMneg keeps the RAW: return the moment it is saved
    // (a JPEG that comes after it is removed by event_proc). Without a RAW (JPEG only), give up after a quiet
    // spell long enough for a RAW to follow its JPEG over USB.
    std::unique_lock<std::mutex> lock(g_state);
    auto has_raw = [] {
        for (const std::string &f : g_capture_files) if (is_raw_path(f)) return true;
        return false;
    };
    auto deadline = std::chrono::steady_clock::now() + std::chrono::seconds(60);
    size_t seen = 0;
    while (!has_raw() && std::chrono::steady_clock::now() < deadline) {
        if (g_capture_files.empty()) {
            g_files_cv.wait_until(lock, deadline);
            continue;
        }
        seen = g_capture_files.size();
        g_files_cv.wait_for(lock, std::chrono::seconds(5));
        if (g_capture_files.size() == seen && !has_raw()) break;
    }
    double saved = now_s();
    g_capturing = false;
    NSMutableArray *files = [NSMutableArray array];
    for (const std::string &f : g_capture_files) [files addObject:@(f.c_str())];
    fprintf(stderr, "capture: shutter %.2f s, saved %.2f s after the shot%s\n", exposed - started, saved - exposed,
            media_before >= 0 ? ", not kept on the card" : "");
    if (!files.count) { *error = @"The camera took the picture but sent no file"; return nil; }
    return @{@"files": files, @"timing": @{@"shutter": @(exposed - started), @"transfer": @(saved - exposed)}};
}

// The press alone: returns as soon as the shutter has fired. The picture arrives later as a file_ready event
// (like a shot made on the camera while watching), so the next press does not wait for the transfer: presses
// first, files after, as fast as the camera takes them.
static NSDictionary *shoot(NSString *incoming, NSString **error) {
    [[NSFileManager defaultManager] createDirectoryAtPath:incoming withIntermediateDirectories:YES attributes:nil error:nil];
    MAIDShootingStructure shot;
    memset(&shot, 0, sizeof shot);
    shot.ShootingType = kNkSDKShootingTypeSingle;
    strlcpy(shot.ImageSavePath, incoming.fileSystemRepresentation, sizeof shot.ImageSavePath);
    {
        std::lock_guard<std::mutex> guard(g_state);
        g_save_folder = incoming.fileSystemRepresentation;
        g_pending_shots++;
    }
    double asked = now_s();
    NKERROR rc = g_Shoot(shot, NULL, NULL);
    while (rc == kNkMAIDAPIResult_InvalidState && now_s() - asked < 8.0) {     // busy with the shot before
        usleep(100000);
        rc = g_Shoot(shot, NULL, NULL);
    }
    if (rc == kNkMAIDAPIResult_InvalidShootingMode) rc = shoot_as_single_frame(shot, "shoot");
    int pending;
    {
        std::lock_guard<std::mutex> guard(g_state);
        if (rc != kNkMAIDResult_NoError && g_pending_shots > 0) g_pending_shots--;
        pending = g_pending_shots;
    }
    if (rc != kNkMAIDResult_NoError) {
        fprintf(stderr, "shoot: StartShooting -> %d after %.2f s\n", (int)rc, now_s() - asked);
        *error = result_text(rc);
        return nil;
    }
    return @{@"shutter": @(now_s() - asked), @"pending": @(pending)};
}

// ------------------------------------------------------------------------------------------------ command loop
static std::mutex g_queue_lock;
static std::condition_variable g_queue_cv;
static std::deque<NSDictionary *> g_queue;
static bool g_stdin_closed = false;
static std::atomic<bool> g_done(false);

static void reader_thread() {
    @autoreleasepool {
        std::string line;
        char buffer[4096];
        ssize_t n;
        while ((n = read(STDIN_FILENO, buffer, sizeof buffer)) > 0) {
            line.append(buffer, (size_t)n);
            size_t pos;
            while ((pos = line.find('\n')) != std::string::npos) {
                std::string one = line.substr(0, pos);
                line.erase(0, pos + 1);
                NSData *data = [NSData dataWithBytes:one.data() length:one.size()];
                id command = [NSJSONSerialization JSONObjectWithData:data options:0 error:nil];
                if ([command isKindOfClass:[NSDictionary class]]) {
                    std::lock_guard<std::mutex> guard(g_queue_lock);
                    g_queue.push_back(command);
                    g_queue_cv.notify_one();
                }
            }
        }
        std::lock_guard<std::mutex> guard(g_queue_lock);
        g_stdin_closed = true;
        g_queue_cv.notify_one();
    }
}

static void reply(id requestId, id result, NSString *error, NSData *binary = nil) {
    if (error) send_frame(@{@"id": requestId ?: [NSNull null], @"error": @{@"code": @0, @"message": error}});
    else send_frame(@{@"id": requestId ?: [NSNull null], @"result": result ?: [NSNull null]}, binary);
}

static void worker_thread(NSString *modulePath) {
    @autoreleasepool {
        NSString *loadError = nil;
        bool ready = load_module(modulePath, &loadError);
        if (ready) {
            g_SetLogging(kkNkSDKLogLevel_SystemError);
            NkMAIDCSCallback callbacks;
            memset(&callbacks, 0, sizeof callbacks);
            callbacks.pfnEventProc = (LPNKFUNC)event_proc;
            callbacks.pUIReqProc = (LPNKFUNC)ui_request_proc;
            callbacks.pProgressProc = (LPNKFUNC)progress_proc;
            callbacks.pDataProc = (LPNKFUNC)data_proc;
            callbacks.pLiveViewDataProc = (LPNKFUNC)live_view_proc;
            NKERROR rc = g_Initialize((LPMAIDAllocateMemory)alloc_memory, (LPMAIDFreeMemory)free_memory, &callbacks,
                                      &g_devices, NULL);
            if (rc != kNkMAIDResult_NoError) {
                ready = false;
                loadError = [NSString stringWithFormat:@"Nikon's SDK did not start (%@)", result_text(rc)];
            }
        }
        if (!ready) send_event(@"unavailable", @{@"message": loadError ?: @"Nikon's SDK is not available"});

        while (true) {
            NSDictionary *command = nil;
            {
                std::unique_lock<std::mutex> lock(g_queue_lock);
                g_queue_cv.wait_for(lock, std::chrono::milliseconds(500),
                                    [] { return !g_queue.empty() || g_stdin_closed; });
                if (!g_queue.empty()) {
                    command = g_queue.front();
                    g_queue.pop_front();
                } else if (g_stdin_closed) {
                    break;
                }
            }
            // live view the window stopped asking for: switch it off (saves the camera's battery and heat)
            if (g_live_on && now_s() - g_live_requested > 3.0) stop_live_view();
            if (!command) continue;
            @autoreleasepool {
                id requestId = command[@"id"];
                NSString *op = command[@"op"];
                NSDictionary *args = [command[@"args"] isKindOfClass:[NSDictionary class]] ? command[@"args"] : @{};
                NSString *error = nil;
                if ([op isEqualToString:@"ping"]) { reply(requestId, @{@"pid": @(getpid())}, nil); continue; }
                if (!ready) { reply(requestId, nil, loadError ?: @"Nikon's SDK is not available"); continue; }
                if ([op isEqualToString:@"detect"]) {
                    NSMutableArray *list = [NSMutableArray array];
                    for (NSDictionary *c in detect_cameras()) [list addObject:@{@"model": c[@"model"], @"port": c[@"port"]}];
                    reply(requestId, list, nil);
                } else if ([op isEqualToString:@"connect"]) {
                    NSString *port = [args[@"port"] isKindOfClass:[NSString class]] ? args[@"port"] : nil;
                    NSDictionary *r = connect_camera(port, &error);
                    reply(requestId, r, error);
                } else if ([op isEqualToString:@"disconnect"]) {
                    disconnect_camera();
                    reply(requestId, @{}, nil);
                } else if (!g_connected) {
                    reply(requestId, nil, @"No camera connected");
                } else if ([op isEqualToString:@"get_config"]) {
                    NSDictionary *r = get_setting(args[@"name"], &error);
                    reply(requestId, r, error);
                } else if ([op isEqualToString:@"set_config"]) {
                    NSDictionary *r = set_setting(args[@"name"], [NSString stringWithFormat:@"%@", args[@"value"]], &error);
                    reply(requestId, r, error);
                } else if ([op isEqualToString:@"list_settings"]) {
                    reply(requestId, list_settings(), nil);
                } else if ([op isEqualToString:@"list_caps"]) {          // diagnostics: everything the camera lists
                    NSMutableArray *caps = [NSMutableArray array];
                    for (ULONG i = 0; g_caps && i < g_caps->ulCapCount; i++) {
                        const NkMAIDCapInfo &c = g_caps->pCapArray[i];
                        [caps addObject:@{@"id": @(c.ulID), @"type": @(c.ulType), @"ops": @(c.ulOperations),
                                          @"visibility": @(c.ulVisibility),
                                          @"label": [NSString stringWithUTF8String:(const char *)c.szDescription] ?: @""}];
                    }
                    reply(requestId, caps, nil);
                } else if ([op isEqualToString:@"zoom"]) {
                    NSString *failed = zoom([args[@"x"] doubleValue], [args[@"y"] doubleValue],
                                            [args[@"level"] isKindOfClass:[NSString class]] ? args[@"level"] : @"100");
                    reply(requestId, failed ? nil : @{}, failed);
                } else if ([op isEqualToString:@"focus_drive"]) {
                    NSString *failed = focus_drive([args[@"direction"] isEqual:@"near"], [args[@"steps"] doubleValue] ?: 100);
                    reply(requestId, failed ? nil : @{}, failed);
                } else if ([op isEqualToString:@"info"]) {
                    reply(requestId, camera_info([args[@"keys"] isKindOfClass:[NSArray class]] ? args[@"keys"] : nil), nil);
                } else if ([op isEqualToString:@"autofocus"]) {
                    NSString *failed = autofocus();
                    reply(requestId, failed ? nil : @{}, failed);
                } else if ([op isEqualToString:@"preview"]) {
                    NSData *jpeg = live_frame(&error);
                    reply(requestId, error ? nil : @{@"jpeg": @YES, @"live": geometry_dict()}, error, jpeg);
                } else if ([op isEqualToString:@"focus_at"]) {
                    id af = args[@"af"];
                    NSString *failed = focus_at([args[@"x"] doubleValue], [args[@"y"] doubleValue],
                                                af == nil || [af boolValue]);
                    reply(requestId, failed ? nil : @{@"live": geometry_dict()}, failed);
                } else if ([op isEqualToString:@"capture"]) {
                    NSDictionary *r = capture(args[@"incoming"], args[@"card"] == nil || [args[@"card"] boolValue], &error);
                    reply(requestId, r, error);
                } else if ([op isEqualToString:@"shoot"]) {
                    NSDictionary *r = shoot(args[@"incoming"], &error);
                    reply(requestId, r, error);
                } else if ([op isEqualToString:@"watch"]) {
                    if ([args[@"incoming"] isKindOfClass:[NSString class]]) set_save_folder(args[@"incoming"]);
                    bool watching;
                    {
                        std::lock_guard<std::mutex> guard(g_state);
                        watching = g_watching = [args[@"on"] boolValue];
                    }
                    reply(requestId, @{@"watching": @(watching)}, nil);
                } else {
                    reply(requestId, nil, [NSString stringWithFormat:@"unknown operation %@", op]);
                }
            }
        }
        if (ready) {
            disconnect_camera();
            g_Free();
        }
        g_done = true;
    }
}

// ------------------------------------------------------------------------------------------------ main
static NSString *find_module(int argc, const char *argv[]) {
    NSFileManager *fm = [NSFileManager defaultManager];
    for (int i = 1; i + 1 < argc; i++)
        if (!strcmp(argv[i], "--module")) return @(argv[i + 1]);
    NSString *env = NSProcessInfo.processInfo.environment[@"SMNEG_NIKON_MODULE"];
    if (env.length) return env;
    NSString *here = [[NSBundle mainBundle].executablePath stringByDeletingLastPathComponent];
    NSString *beside = [here stringByAppendingPathComponent:@"TypeCommon Module.bundle"];
    return [fm fileExistsAtPath:beside] ? beside : nil;
}

int main(int argc, const char *argv[]) {
    @autoreleasepool {
        // stdout carries frames only: keep the real one, send everything else (the SDK's prints) to stderr
        g_out = dup(STDOUT_FILENO);
        dup2(STDERR_FILENO, STDOUT_FILENO);

        NSString *module = find_module(argc, argv);
        if (!module) {
            send_event(@"unavailable", @{@"message": @"Nikon's module (TypeCommon Module.bundle) was not found"});
        }
        std::thread(reader_thread).detach();
        std::thread worker(worker_thread, module ?: @"");
        worker.detach();
        // Nikon's SDK needs the main thread's run loop (USB and camera notifications arrive through it).
        while (!g_done) CFRunLoopRunInMode(kCFRunLoopDefaultMode, 0.01, false);
    }
    return 0;
}
