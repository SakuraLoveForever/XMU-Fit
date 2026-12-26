#import <AppKit/AppKit.h>
#import <WebKit/WebKit.h>

// Load the real loopback site in a fresh WebKit session, without Tauri IPC.
int main(int argc, const char **argv) {
    @autoreleasepool {
        if (argc != 2) return 2;
        [NSApplication sharedApplication];
        NSURL *url = [NSURL URLWithString:[NSString stringWithUTF8String:argv[1]]];
        if (![url.host isEqualToString:@"127.0.0.1"]) return 2;
        WKWebViewConfiguration *config = [WKWebViewConfiguration new];
        config.websiteDataStore = WKWebsiteDataStore.nonPersistentDataStore;
        WKWebView *view = [[WKWebView alloc] initWithFrame:NSMakeRect(0, 0, 1080, 800)
                                             configuration:config];
        [view loadRequest:[NSURLRequest requestWithURL:url]];
        NSDate *deadline = [NSDate dateWithTimeIntervalSinceNow:25];
        __block BOOL pending = NO, success = NO;
        __block NSString *status = @"no document";
        // Exercise drafts only. Do not enable or save an automatic booking plan.
        NSString *probe = @"(() => { const nav=document.querySelectorAll('aside nav button:enabled');"
                          "if(nav.length!==7) return 'navigation count: '+nav.length;"
                          "if(!document.querySelector('main')) return 'missing main';"
                          "const tab=document.querySelector('aside nav [aria-label=\"预约计划\"]');"
                          "if(!tab) return 'missing plan navigation';"
                          "if(tab.getAttribute('aria-current')!=='page') { tab.click(); return 'switching plan'; }"
                          "const plan=document.querySelector('.plan-grid'); if(!plan) return 'loading plan';"
                          "const enabled=plan.querySelector('.plan-enable-wrap [role=switch]');"
                          "if(!enabled || enabled.checked) return 'plan must remain disabled';"
                          "const modes=plan.querySelectorAll('[role=group][aria-label=\"计划类型\"] button');"
                          "if(modes.length!==2) return 'missing plan modes';"
                          "const state=window.__fitnessPlanProbe ||= {phase:'weekly'};"
                          "const days=plan.querySelectorAll('.wk-grid button');"
                          "const date=plan.querySelector('.ex-controls input[type=date]');"
                          "const chips=()=>[...plan.querySelectorAll('.ex-chip')];"
                          "const matching=()=>chips().find(chip=>chip.querySelector('b')?.textContent===state.day);"
                          "if(state.phase==='weekly') {"
                          "const time=plan.querySelector('.plan-row-3 input[type=time]');"
                          "const add=plan.querySelector('.ex-add-btn');"
                          "if(days.length!==7 || !time?.value || !date || !add || add.disabled) return 'missing weekly date controls';"
                          "if(!/^\\d{4}-\\d{2}-\\d{2}$/.test(date.value) || !date.validity.valid) return 'invalid exception date';"
                          "state.day=date.value; add.click(); state.phase='exception'; return 'adding date exception'; }"
                          "if(state.phase==='exception') {"
                          "if(!matching()?.classList.contains('rest')) return 'waiting for date exception';"
                          "modes[0].click(); state.phase='once'; return 'switching once'; }"
                          "if(state.phase==='once') {"
                          "const once=plan.querySelector('.plan-row-3 input[type=datetime-local]');"
                          "if(!once?.value || !once.validity.valid || days.length) return 'missing once date control';"
                          "modes[1].click(); state.phase='restored'; return 'restoring weekly'; }"
                          "if(state.phase==='restored') {"
                          "if(days.length!==7 || !date) return 'waiting for weekly controls';"
                          "const remove=matching()?.querySelector('button'); if(!remove) return 'lost date exception';"
                          "remove.click(); state.phase='clean'; return 'removing date exception'; }"
                          "return days.length===7 && date && !matching() ? 'ok' : 'waiting for exception removal'; })()";
        while (!success && deadline.timeIntervalSinceNow > 0) {
            if (!pending && !view.loading) {
                pending = YES;
                [view evaluateJavaScript:probe completionHandler:^(id result, NSError *error) {
                    status = error ? error.localizedDescription : [result description];
                    success = [status isEqualToString:@"ok"];
                    pending = NO;
                }];
            }
            [NSRunLoop.currentRunLoop runUntilDate:[NSDate dateWithTimeIntervalSinceNow:0.15]];
        }
        NSLog(@"Local web navigation and plan controls: %@", status);
        return success ? 0 : 1;
    }
}
