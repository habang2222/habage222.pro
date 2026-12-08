import tempfile
import unittest
from pathlib import Path

from app import create_app


class OnlineGamesTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.url = 'https://test.example'
        self.app = create_app(dict(TESTING=True, BASE_URL=self.url,
                                   DATABASE=str(Path(temporary.name) / 'games.sqlite3'),
                                   SECRET_KEY='test-online-games-' * 3))
        self.a, self.b, self.spectator = [self.app.test_client() for _ in range(3)]
        for client in (self.a,self.b,self.spectator):
            self.get(client,'/api/games/lobby')

    def get(self, client, path):
        return client.get(path,base_url=self.url)

    def post(self, client, path, data):
        token = self.get(client,'/api/session').json['csrfToken']
        return client.post(path,base_url=self.url,json=data,headers={'Origin':self.url,'X-CSRF-Token':token})

    def setup_room(self, mode, size, public):
        created = self.post(self.a,'/api/games/rooms',dict(mode=mode,size=size,public=public))
        self.assertEqual(created.status_code,201,created.json)
        return '/api/games/rooms/' + created.json['code'], created.json

    def act(self, client, path, kind, **data):
        version = self.get(client,path).json['version']
        return self.post(client,path+'/action',{'version':version,'kind':kind,**data})

    def test_public_invite_join_spectate_win_line_and_rematch(self):
        path, room = self.setup_room('gomoku',15,True)
        self.assertEqual(self.get(self.b,'/api/games/lobby').json['rooms'][0]['code'],room['code'])
        self.assertEqual(self.act(self.a,path,'move',x=0,y=0).status_code,409)
        self.assertEqual(self.post(self.b,path+'/join',{}).json['side'],1)
        self.assertEqual(self.post(self.spectator,path+'/join',{}).status_code,409)
        self.assertEqual(self.act(self.spectator,path,'move',x=0,y=0).status_code,403)
        self.assertEqual(self.act(self.b,path,'move',x=1,y=1).status_code,422)
        version = self.get(self.a,path).json['version']
        self.assertEqual(self.act(self.a,path,'move',x=0,y=0).status_code,200)
        stale = self.post(self.b,path+'/action',dict(kind='move',x=0,y=1,version=version))
        self.assertEqual(stale.status_code,409)
        for x in range(4):
            self.assertEqual(self.act(self.b,path,'move',x=x,y=1).status_code,200)
            self.assertEqual(self.act(self.a,path,'move',x=x+1,y=0).status_code,200)
        watched = self.get(self.spectator,path).json
        self.assertEqual(watched['position']['winLine'],[{'x':0,'y':0},{'x':4,'y':0}])
        self.assertEqual(watched['position']['result'],{'winner':0,'reason':'five'})
        self.assertEqual(watched['totals'],[1,0,0])
        self.assertEqual(self.get(self.b,path+'?since='+str(watched['version'])).status_code,204)
        self.assertEqual(self.act(self.a,path,'rematch').json['round'],1)
        second = self.act(self.b,path,'rematch').json
        self.assertEqual((second['round'],second['side'],second['totals']), (2,0,[1,0,0]))
        self.assertEqual(self.act(self.a,path,'resign').json['totals'],[1,1,0])

    def test_private_go_room_score_approval_resets_when_dead_stones_change(self):
        path, room = self.setup_room('go',9,False)
        self.assertNotIn(room['code'],[r['code'] for r in self.get(self.b,'/api/games/lobby').json['rooms']])
        self.assertEqual(self.post(self.b,path+'/join',{}).status_code,200)
        self.assertEqual(self.act(self.a,path,'move',x=4,y=4).status_code,200)
        self.assertEqual(self.act(self.b,path,'pass').status_code,200)
        self.assertTrue(self.act(self.a,path,'pass').json['position']['scoring'])
        self.assertEqual(self.act(self.a,path,'approveScore').json['scoreVotes'],1)
        self.assertEqual(self.act(self.b,path,'dead',x=4,y=4).json['scoreVotes'],0)
        self.assertIsNone(self.act(self.b,path,'approveScore').json['position']['result'])
        result = self.act(self.a,path,'approveScore').json
        self.assertEqual(result['position']['estimate']['points'],{'black':0,'white':6.5})
        self.assertEqual(result['totals'],[0,1,0])
        self.assertEqual(result['position']['result']['reason'],'score')

    def test_chess_and_janggi_enforce_piece_movement(self):
        chess, _ = self.setup_room('chess',8,False)
        self.post(self.b,chess+'/join',{})
        self.assertEqual(self.act(self.a,chess,'move',x=4,y=6,toX=4,toY=3).status_code,422)
        self.assertEqual(self.act(self.a,chess,'move',x=4,y=6,toX=4,toY=4).json['position']['board'][4][4]['kind'],'p')
        janggi, _ = self.setup_room('janggi',9,False)
        self.post(self.b,janggi+'/join',{})
        self.assertEqual(self.act(self.a,janggi,'move',x=1,y=7,toX=1,toY=5).status_code,422)
        self.assertEqual(self.act(self.a,janggi,'move',x=0,y=6,toX=0,toY=5).json['position']['board'][5][0]['kind'],'pawn')
