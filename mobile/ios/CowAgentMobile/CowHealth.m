#import <HealthKit/HealthKit.h>
#import <React/RCTBridgeModule.h>

/**
 * Reads what the phone, a watch and other apps have recorded in Apple Health. iOS asks the user
 * once per kind of data, and never tells an app which kinds it may not read: those just come
 * back empty.
 */
@interface CowHealth : NSObject <RCTBridgeModule>
@end

static const NSUInteger MAX_SAMPLES = 5000;
// Pieces of sleep less than this apart are one night.
static const NSTimeInterval NIGHT_GAP = 60 * 60;

@implementation CowHealth {
  HKHealthStore *_store;
}

RCT_EXPORT_MODULE()

+ (BOOL)requiresMainQueueSetup
{
  return NO;
}

- (NSDictionary *)constantsToExport
{
  return @{@"available" : @([HKHealthStore isHealthDataAvailable])};
}

- (HKHealthStore *)store
{
  if (!_store) {
    _store = [HKHealthStore new];
  }
  return _store;
}

static NSSet<HKObjectType *> *ObjectTypes(NSArray<NSString *> *types)
{
  NSMutableSet *set = [NSMutableSet set];
  if ([types containsObject:@"steps"]) {
    [set addObject:[HKQuantityType quantityTypeForIdentifier:HKQuantityTypeIdentifierStepCount]];
  }
  if ([types containsObject:@"heart_rate"]) {
    [set addObject:[HKQuantityType quantityTypeForIdentifier:HKQuantityTypeIdentifierHeartRate]];
  }
  if ([types containsObject:@"oxygen"]) {
    [set addObject:[HKQuantityType quantityTypeForIdentifier:HKQuantityTypeIdentifierOxygenSaturation]];
  }
  if ([types containsObject:@"sleep"]) {
    [set addObject:[HKCategoryType categoryTypeForIdentifier:HKCategoryTypeIdentifierSleepAnalysis]];
  }
  if ([types containsObject:@"exercise"]) {
    [set addObject:[HKObjectType workoutType]];
  }
  return set;
}

static NSNumber *Ms(NSDate *date)
{
  return @(date.timeIntervalSince1970 * 1000);
}

/** `types` from steps, sleep, heart_rate, oxygen, exercise; `start` and `end` are local midnights in epoch ms. */
RCT_EXPORT_METHOD(read : (NSArray<NSString *> *)types start : (double)start end : (double)end resolve : (RCTPromiseResolveBlock)resolve reject : (RCTPromiseRejectBlock)reject)
{
  if (![HKHealthStore isHealthDataAvailable]) {
    reject(@"health_unavailable", @"Apple Health is not available on this device.", nil);
    return;
  }
  NSSet *readTypes = ObjectTypes(types);
  if (!readTypes.count) {
    resolve(@{});
    return;
  }
  [self.store requestAuthorizationToShareTypes:nil
                                     readTypes:readTypes
                                    completion:^(BOOL success, NSError *error) {
                                      if (!success) {
                                        reject(@"failed", error.localizedDescription ?: @"Apple Health did not answer.", error);
                                        return;
                                      }
                                      [self readTypes:types
                                                 from:[NSDate dateWithTimeIntervalSince1970:start / 1000]
                                                   to:[NSDate dateWithTimeIntervalSince1970:end / 1000]
                                              resolve:resolve];
                                    }];
}

- (void)readTypes:(NSArray<NSString *> *)types from:(NSDate *)from to:(NSDate *)to resolve:(RCTPromiseResolveBlock)resolve
{
  NSMutableDictionary *out = [NSMutableDictionary dictionary];
  NSMutableSet<NSString *> *sources = [NSMutableSet set];
  dispatch_group_t group = dispatch_group_create();
  void (^put)(NSString *, NSArray *, NSSet<NSString *> *) = ^(NSString *key, NSArray *value, NSSet<NSString *> *names) {
    @synchronized(out) {
      out[key] = value;
      [sources unionSet:names];
    }
  };
  HKUnit *bpm = [[HKUnit countUnit] unitDividedByUnit:[HKUnit minuteUnit]];

  if ([types containsObject:@"steps"]) {
    [self daily:HKQuantityTypeIdentifierStepCount options:HKStatisticsOptionCumulativeSum from:from to:to group:group
           fill:^(HKStatistics *s, NSMutableDictionary *day) {
             HKQuantity *sum = s.sumQuantity;
             if (sum) {
               day[@"count"] = @([sum doubleValueForUnit:[HKUnit countUnit]]);
             }
           }
           done:^(NSArray *days, NSSet *names) { put(@"steps", days, names); }];
  }
  if ([types containsObject:@"heart_rate"]) {
    [self daily:HKQuantityTypeIdentifierHeartRate
        options:HKStatisticsOptionDiscreteAverage | HKStatisticsOptionDiscreteMin | HKStatisticsOptionDiscreteMax
           from:from to:to group:group
           fill:^(HKStatistics *s, NSMutableDictionary *day) {
             if (s.averageQuantity) {
               day[@"avg"] = @([s.averageQuantity doubleValueForUnit:bpm]);
               day[@"min"] = @([s.minimumQuantity doubleValueForUnit:bpm]);
               day[@"max"] = @([s.maximumQuantity doubleValueForUnit:bpm]);
             }
           }
           done:^(NSArray *days, NSSet *names) { put(@"heartRate", days, names); }];
  }
  if ([types containsObject:@"oxygen"]) {
    [self daily:HKQuantityTypeIdentifierOxygenSaturation
        options:HKStatisticsOptionDiscreteAverage | HKStatisticsOptionDiscreteMin
           from:from to:to group:group
           fill:^(HKStatistics *s, NSMutableDictionary *day) {
             if (s.averageQuantity) {
               day[@"avg"] = @([s.averageQuantity doubleValueForUnit:[HKUnit percentUnit]] * 100);
               day[@"min"] = @([s.minimumQuantity doubleValueForUnit:[HKUnit percentUnit]] * 100);
             }
           }
           done:^(NSArray *days, NSSet *names) { put(@"oxygen", days, names); }];
  }
  if ([types containsObject:@"sleep"]) {
    // Nights are counted on the day they end, so a night begun the evening before the range is in it.
    NSDate *since = [from dateByAddingTimeInterval:-24 * 60 * 60];
    [self samples:[HKCategoryType categoryTypeForIdentifier:HKCategoryTypeIdentifierSleepAnalysis] from:since to:to group:group
             done:^(NSArray<HKSample *> *found) {
               NSMutableSet *names = [NSMutableSet set];
               NSMutableArray *nights = [NSMutableArray array];
               for (NSDictionary *night in [CowHealth nights:(NSArray<HKCategorySample *> *)found names:names]) {
                 double endMs = [night[@"end"] doubleValue];
                 if (endMs >= from.timeIntervalSince1970 * 1000 && endMs < to.timeIntervalSince1970 * 1000) {
                   [nights addObject:night];
                 }
               }
               put(@"sleep", nights, names);
             }];
  }
  if ([types containsObject:@"exercise"]) {
    [self samples:[HKObjectType workoutType] from:from to:to group:group
             done:^(NSArray<HKSample *> *found) {
               NSMutableSet *names = [NSMutableSet set];
               NSMutableArray *workouts = [NSMutableArray array];
               for (HKWorkout *w in found) {
                 [names addObject:w.sourceRevision.source.name];
                 [workouts addObject:@{
                   @"start" : Ms(w.startDate),
                   @"end" : Ms(w.endDate),
                   @"type" : [CowHealth workoutName:w.workoutActivityType],
                 }];
               }
               put(@"exercise", workouts, names);
             }];
  }

  dispatch_group_notify(group, dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
    out[@"sources"] = [sources.allObjects sortedArrayUsingSelector:@selector(compare:)];
    resolve(out);
  });
}

/** One entry a day that has data, with what `fill` takes from that day's statistics. */
- (void)daily:(HKQuantityTypeIdentifier)identifier
      options:(HKStatisticsOptions)options
         from:(NSDate *)from
           to:(NSDate *)to
        group:(dispatch_group_t)group
         fill:(void (^)(HKStatistics *, NSMutableDictionary *))fill
         done:(void (^)(NSArray *, NSSet<NSString *> *))done
{
  NSDateComponents *interval = [NSDateComponents new];
  interval.day = 1;
  NSPredicate *predicate = [HKQuery predicateForSamplesWithStartDate:from endDate:to options:HKQueryOptionStrictStartDate];
  HKStatisticsCollectionQuery *query =
      [[HKStatisticsCollectionQuery alloc] initWithQuantityType:[HKQuantityType quantityTypeForIdentifier:identifier]
                                        quantitySamplePredicate:predicate
                                                        options:options | HKStatisticsOptionSeparateBySource
                                                     anchorDate:from
                                             intervalComponents:interval];
  dispatch_group_enter(group);
  query.initialResultsHandler = ^(HKStatisticsCollectionQuery *q, HKStatisticsCollection *results, NSError *error) {
    NSMutableArray *days = [NSMutableArray array];
    NSMutableSet *names = [NSMutableSet set];
    [results enumerateStatisticsFromDate:from
                                  toDate:[to dateByAddingTimeInterval:-1]
                               withBlock:^(HKStatistics *s, BOOL *stop) {
                                 NSMutableDictionary *day = [NSMutableDictionary dictionary];
                                 fill(s, day);
                                 if (day.count) {
                                   day[@"day"] = Ms(s.startDate);
                                   [days addObject:day];
                                   for (HKSource *source in s.sources) {
                                     [names addObject:source.name];
                                   }
                                 }
                               }];
    done(days, names);
    dispatch_group_leave(group);
  };
  [self.store executeQuery:query];
}

- (void)samples:(HKSampleType *)type from:(NSDate *)from to:(NSDate *)to group:(dispatch_group_t)group done:(void (^)(NSArray<HKSample *> *))done
{
  NSPredicate *predicate = [HKQuery predicateForSamplesWithStartDate:from endDate:to options:HKQueryOptionNone];
  NSSortDescriptor *byStart = [NSSortDescriptor sortDescriptorWithKey:HKSampleSortIdentifierStartDate ascending:YES];
  dispatch_group_enter(group);
  HKSampleQuery *query = [[HKSampleQuery alloc] initWithSampleType:type
                                                         predicate:predicate
                                                             limit:MAX_SAMPLES
                                                   sortDescriptors:@[ byStart ]
                                                    resultsHandler:^(HKSampleQuery *q, NSArray<__kindof HKSample *> *results, NSError *error) {
                                                      done(results ?: @[]);
                                                      dispatch_group_leave(group);
                                                    }];
  [self.store executeQuery:query];
}

/**
 * Apple Health keeps sleep as pieces, from the phone (in bed, asleep) and a watch (its stages),
 * often both for the same night. Pieces close together are one night; where stages were
 * recorded, the plain "asleep" pieces of the same night would count that sleep twice.
 */
+ (NSArray<NSDictionary *> *)nights:(NSArray<HKCategorySample *> *)pieces names:(NSMutableSet *)names
{
  NSMutableArray *nights = [NSMutableArray array];
  __block NSDate *start = nil, *end = nil;
  __block NSMutableDictionary<NSString *, NSNumber *> *minutes = nil;
  void (^close)(void) = ^{
    if (!start) {
      return;
    }
    if (minutes[@"deep"] || minutes[@"light"] || minutes[@"rem"]) {
      [minutes removeObjectForKey:@"asleep"];
    }
    [nights addObject:@{@"start" : Ms(start), @"end" : Ms(end), @"stages" : [minutes copy]}];
  };
  for (HKCategorySample *piece in pieces) {
    if (!start || [piece.startDate timeIntervalSinceDate:end] > NIGHT_GAP) {
      close();
      start = piece.startDate;
      end = piece.endDate;
      minutes = [NSMutableDictionary dictionary];
    }
    if ([piece.endDate compare:end] == NSOrderedDescending) {
      end = piece.endDate;
    }
    [names addObject:piece.sourceRevision.source.name];
    NSString *stage = [CowHealth stageName:piece.value];
    if (stage) {
      double m = [piece.endDate timeIntervalSinceDate:piece.startDate] / 60;
      minutes[stage] = @(minutes[stage].doubleValue + m);
    }
  }
  close();
  return nights;
}

/** HKCategoryValueSleepAnalysis by number, since its stages only have names from iOS 16. */
+ (NSString *)stageName:(NSInteger)value
{
  switch (value) {
    case 1:
      return @"asleep";
    case 2:
      return @"awake";
    case 3:
      return @"light";
    case 4:
      return @"deep";
    case 5:
      return @"rem";
    default:
      return nil;
  }
}

+ (NSString *)workoutName:(HKWorkoutActivityType)type
{
  switch (type) {
    case HKWorkoutActivityTypeWalking:
      return @"walking";
    case HKWorkoutActivityTypeRunning:
      return @"running";
    case HKWorkoutActivityTypeHiking:
      return @"hiking";
    case HKWorkoutActivityTypeCycling:
      return @"cycling";
    case HKWorkoutActivityTypeSwimming:
      return @"swimming";
    case HKWorkoutActivityTypeElliptical:
      return @"elliptical";
    case HKWorkoutActivityTypeRowing:
      return @"rowing";
    case HKWorkoutActivityTypeStairClimbing:
    case HKWorkoutActivityTypeStairs:
      return @"stair_climbing";
    case HKWorkoutActivityTypeTraditionalStrengthTraining:
    case HKWorkoutActivityTypeFunctionalStrengthTraining:
      return @"strength_training";
    case HKWorkoutActivityTypeHighIntensityIntervalTraining:
      return @"hiit";
    case HKWorkoutActivityTypeYoga:
      return @"yoga";
    case HKWorkoutActivityTypePilates:
      return @"pilates";
    case HKWorkoutActivityTypeCardioDance:
    case HKWorkoutActivityTypeSocialDance:
      return @"dancing";
    case HKWorkoutActivityTypeBadminton:
      return @"badminton";
    case HKWorkoutActivityTypeBasketball:
      return @"basketball";
    case HKWorkoutActivityTypeSoccer:
      return @"soccer";
    case HKWorkoutActivityTypeTennis:
      return @"tennis";
    case HKWorkoutActivityTypeTableTennis:
      return @"table_tennis";
    case HKWorkoutActivityTypeDownhillSkiing:
    case HKWorkoutActivityTypeCrossCountrySkiing:
      return @"skiing";
    default:
      return @"other";
  }
}

@end
