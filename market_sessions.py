"""Fixed UTC reporting buckets for comparable trading-session research."""
SESSIONS = ('Asia hours','London morning','London–New York overlap hours','New York afternoon','Rollover hours')


def session(timestamp):
    hour = timestamp % 86400 // 3600
    return SESSIONS[0 if hour<7 else 1 if hour<13 else 2 if hour<17 else 3 if hour<22 else 4]


def session_totals(opportunities, trades):
    result={name:dict(setups=0,trades=0,wins=0,net_r=0.,average_r=None) for name in SESSIONS}
    for timestamp in opportunities:
        result[session(timestamp)]['setups']+=1
    for timestamp,value in trades:
        row=result[session(timestamp)]
        row['trades']+=1
        row['wins']+=int(value>0)
        row['net_r']+=value
    for row in result.values():
        if row['trades']:
            row['average_r']=row['net_r']/row['trades']
    return result
