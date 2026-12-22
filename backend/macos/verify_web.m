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
        NSString *probe = @"(() => { const nav=document.querySelectorAll('nav button:enabled');"
                          "if(nav.length!==7) return 'navigation count: '+nav.length;"
                          "if(!document.querySelector('main')) return 'missing main';"
                          "if(!document.querySelector('main .plan-grid')) { nav[1].click(); return 'switching'; }"
                          "const weekly=document.querySelector('.plan-head .pill-seg button:nth-child(2)');"
                          "if(!weekly) return 'missing weekly mode';"
                          "if(!weekly.classList.contains('on')) { weekly.click(); return 'switching mode'; }"
                          "return document.querySelectorAll('.plan-week-row .wk-grid button[aria-pressed]').length===7?'ok':'loading plan'; })()";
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
