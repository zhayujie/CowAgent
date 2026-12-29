#import <AVFoundation/AVFoundation.h>
#import <React/RCTBridgeModule.h>
#import <React/RCTEventEmitter.h>

/*
 * The microphone as raw audio while it records: 16 kHz mono 16-bit PCM, sent to
 * JS as `cowPcm` events of {data: base64, level: 0..1}.
 */

static const double kSampleRate = 16000;
/** 75 ms. A multiple of 3, so the base64 of the pieces can be joined as text. */
static const NSUInteger kPieceBytes = 2400;

@interface CowPcm : RCTEventEmitter <RCTBridgeModule>
@end

@implementation CowPcm {
  AVAudioEngine *_engine;
  // Audio not sent yet. Touched only on the module's queue.
  NSMutableData *_pending;
  BOOL _observed;
}

RCT_EXPORT_MODULE()

+ (BOOL)requiresMainQueueSetup
{
  return NO;
}

- (dispatch_queue_t)methodQueue
{
  static dispatch_queue_t queue;
  static dispatch_once_t once;
  dispatch_once(&once, ^{
    queue = dispatch_queue_create("ai.cowagent.pcm", DISPATCH_QUEUE_SERIAL);
  });
  return queue;
}

- (NSArray<NSString *> *)supportedEvents
{
  return @[ @"cowPcm" ];
}

- (void)startObserving
{
  _observed = YES;
}

- (void)stopObserving
{
  _observed = NO;
}

- (void)invalidate
{
  dispatch_async(self.methodQueue, ^{
    [self close];
  });
  [super invalidate];
}

/** Rejects with `permission` when the user does not allow the microphone. */
RCT_EXPORT_METHOD(start : (RCTPromiseResolveBlock)resolve reject : (RCTPromiseRejectBlock)reject)
{
  [AVAudioSession.sharedInstance requestRecordPermission:^(BOOL granted) {
    dispatch_async(self.methodQueue, ^{
      if (!granted) {
        reject(@"permission", @"Microphone access was denied", nil);
        return;
      }
      NSError *error = nil;
      if ([self open:&error]) {
        resolve(nil);
      } else {
        [self close];
        reject(@"start_failed", error.localizedDescription ?: @"The microphone is not available", error);
      }
    });
  }];
}

/** Resolves with the audio recorded since the last event. */
RCT_EXPORT_METHOD(stop : (RCTPromiseResolveBlock)resolve reject : (RCTPromiseRejectBlock)reject)
{
  [self close];
  // Buffers the tap has handed over already are in the queue ahead of this.
  dispatch_async(self.methodQueue, ^{
    NSString *rest = [self->_pending base64EncodedStringWithOptions:0] ?: @"";
    self->_pending = nil;
    resolve(rest);
  });
}

- (void)close
{
  if (!_engine) {
    return;
  }
  [_engine.inputNode removeTapOnBus:0];
  [_engine stop];
  _engine = nil;
}

- (BOOL)open:(NSError **)error
{
  [self close];
  _pending = [NSMutableData data];
  // The same session as the file recorder and the player, which share it.
  AVAudioSession *session = AVAudioSession.sharedInstance;
  AVAudioSessionCategoryOptions options =
      AVAudioSessionCategoryOptionDefaultToSpeaker | AVAudioSessionCategoryOptionAllowBluetooth;
  if (![session setCategory:AVAudioSessionCategoryPlayAndRecord
                       mode:AVAudioSessionModeDefault
                    options:options
                      error:error] ||
      ![session setActive:YES error:error]) {
    return NO;
  }

  _engine = [AVAudioEngine new];
  AVAudioInputNode *input = _engine.inputNode;
  AVAudioFormat *source = [input outputFormatForBus:0];
  if (source.sampleRate <= 0 || source.channelCount == 0) {
    return NO;
  }
  AVAudioFormat *target = [[AVAudioFormat alloc] initWithCommonFormat:AVAudioPCMFormatInt16
                                                           sampleRate:kSampleRate
                                                             channels:1
                                                          interleaved:YES];
  AVAudioConverter *converter = [[AVAudioConverter alloc] initFromFormat:source toFormat:target];
  if (!converter) {
    return NO;
  }
  __weak CowPcm *weakSelf = self;
  [input installTapOnBus:0
              bufferSize:(AVAudioFrameCount)(source.sampleRate * 0.05)
                  format:source
                   block:^(AVAudioPCMBuffer *buffer, AVAudioTime *when) {
                     CowPcm *strongSelf = weakSelf;
                     NSData *pcm = ConvertBuffer(converter, buffer, target);
                     if (strongSelf && pcm.length) {
                       dispatch_async(strongSelf.methodQueue, ^{
                         [strongSelf add:pcm];
                       });
                     }
                   }];
  [_engine prepare];
  return [_engine startAndReturnError:error];
}

static NSData *ConvertBuffer(AVAudioConverter *converter, AVAudioPCMBuffer *buffer, AVAudioFormat *target)
{
  AVAudioFrameCount capacity = (AVAudioFrameCount)(buffer.frameLength * kSampleRate / buffer.format.sampleRate) + 32;
  AVAudioPCMBuffer *out = [[AVAudioPCMBuffer alloc] initWithPCMFormat:target frameCapacity:capacity];
  __block BOOL given = NO;
  AVAudioConverterOutputStatus status =
      [converter convertToBuffer:out
                           error:nil
              withInputFromBlock:^AVAudioBuffer *(AVAudioPacketCount count, AVAudioConverterInputStatus *input) {
                // More comes with the next buffer; the converter keeps its state until then.
                *input = given ? AVAudioConverterInputStatus_NoDataNow : AVAudioConverterInputStatus_HaveData;
                AVAudioBuffer *next = given ? nil : buffer;
                given = YES;
                return next;
              }];
  if (status == AVAudioConverterOutputStatus_Error) {
    return nil;
  }
  return [NSData dataWithBytes:out.int16ChannelData[0] length:out.frameLength * sizeof(int16_t)];
}

- (void)add:(NSData *)pcm
{
  [_pending appendData:pcm];
  while (_pending.length >= kPieceBytes) {
    NSData *piece = [_pending subdataWithRange:NSMakeRange(0, kPieceBytes)];
    [_pending replaceBytesInRange:NSMakeRange(0, kPieceBytes) withBytes:NULL length:0];
    if (_observed) {
      [self sendEventWithName:@"cowPcm"
                         body:@{@"data" : [piece base64EncodedStringWithOptions:0], @"level" : @(Level(piece))}];
    }
  }
}

/** Loudness on the scale the file recorder uses: -60 dB is 0, full scale is 1. */
static double Level(NSData *pcm)
{
  const int16_t *samples = pcm.bytes;
  NSUInteger count = pcm.length / sizeof(int16_t);
  double sum = 0;
  for (NSUInteger i = 0; i < count; i++) {
    double sample = samples[i] / 32768.0;
    sum += sample * sample;
  }
  double db = 20 * log10(MAX(sqrt(sum / count), 1e-6));
  return MAX(0, MIN(1, (db + 60) / 60));
}

@end
